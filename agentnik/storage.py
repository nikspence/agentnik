"""Local history and credentials. Sessions never contain API keys."""
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
import uuid
from .sessions import SessionError, validate_session
from .search_providers import SEARCH_PROVIDERS

def default_home():
    if os.getenv('AGENTNIK_HOME'): return Path(os.environ['AGENTNIK_HOME'])
    if sys.platform == 'win32': return Path(os.getenv('LOCALAPPDATA', Path.home()/'AppData/Local'))/'Agentnik'
    if sys.platform == 'darwin': return Path.home()/'Library/Application Support/Agentnik'
    return Path(os.getenv('XDG_DATA_HOME', Path.home()/'.local/share'))/'agentnik'

def safe_connection(c):
    return {k:v for k,v in c.items() if k not in ('api_key', 'credential_id')}

class ConfigurationError(ValueError):
    """Unreadable settings are preserved for repair, never silently replaced."""


def load_config(path):
    if not path.exists(): return {'version':1,'connections':{},'settings':{}}
    try:
        if path.stat().st_size>4_000_000: raise ValueError()
        config=json.loads(path.read_text(encoding='utf-8-sig'))
        if not isinstance(config,dict): raise ValueError()
        if type(config.get('version',1)) is not int or config.get('version',1)!=1: raise ValueError()
        from .core import validate_connections
        validate_connections({'connections':config.get('connections',{})})
        for entry in config.get('connections',{}).values():
            for field in ('credential_id','_capability_scope'):
                if field in entry and (not isinstance(entry[field],str) or len(entry[field])>128): raise ValueError()
        settings=config.get('settings',{})
        if not isinstance(settings,dict): raise ValueError()
        if 'theme' in settings and settings['theme'] not in ('System','Light','Dark'): raise ValueError()
        if 'language' in settings and (not isinstance(settings['language'],str) or not 1<=len(settings['language'])<=32): raise ValueError()
        for field in ('font_size','composer_height'):
            if field in settings and (type(settings[field]) is not int or settings[field]<=0): raise ValueError()
        for field in ('prompts_visible','history_visible','relaxed_tls','web_search_enabled','decision_advice_enabled','mcp_access_enabled'):
            if field in settings and type(settings[field]) is not bool: raise ValueError()
        if 'research_scope_salt' in settings and (not isinstance(settings['research_scope_salt'],str) or len(settings['research_scope_salt'])!=32 or any(c not in '0123456789abcdef' for c in settings['research_scope_salt'])):raise ValueError()
        if settings.get('mcp_priority','first') not in ('first','last'):raise ValueError()
        if settings.get('research_policy','Provider first') not in ('Provider first','Agentnik first'):raise ValueError()
        if settings.get('research_access_policy','public_fetch') not in ('public_fetch','strict_public'):raise ValueError()
        from .code_limits import coding_limits,goal_limits
        from .tools import chat_limits
        if 'coding_limits' in settings:coding_limits(settings['coding_limits'])
        if 'coding_goal_limits' in settings:goal_limits(settings['coding_goal_limits'])
        if 'chat_research_limits' in settings:chat_limits(settings['chat_research_limits'])
        if 'image_generation' in settings:
            from .image_settings import validate_image_settings
            validate_image_settings(settings['image_generation'])
        if 'decision_model' in settings:
            value=settings['decision_model']
            if not isinstance(value,dict) or set(value)!={'connection','model'} or any(not isinstance(v,str) or len(v)>512 for v in value.values()):raise ValueError()
        backends=config.get('web_backends',[])
        if not isinstance(backends,list) or len(backends)>5: raise ValueError()
        ids=set()
        for entry in backends:
            if not isinstance(entry,dict) or not isinstance(entry.get('id'),str) or not entry['id'] or entry['id'] in ids: raise ValueError()
            ids.add(entry['id'])
            for field in ('kind','name','credential_id','api_key'):
                if field in entry and not isinstance(entry[field],str): raise ValueError()
        from .research_settings import validate_research_config
        validate_research_config(config)
        from .subagent_capabilities import validate as validate_subagent_capabilities
        validate_subagent_capabilities(config)
        from .mcp_support import validate_servers
        validate_servers(config.get('mcp_servers',[]))
        config.setdefault('connections',{}); config.setdefault('settings',{})
        return config
    except (ValueError,TypeError,AttributeError,OSError,RecursionError):
        raise ConfigurationError(f'Cannot load connection settings from {path}. The original file has been preserved. Restore a known-good copy or repair the JSON and supported settings/version, then restart Agentnik.') from None


class Store:
    def __init__(self, root=None, *, read_only_history=False):
        self.root = Path(root) if root else default_home()
        if read_only_history:
            database_uri = (self.root / 'history.sqlite3').absolute().as_uri()
            self.db = sqlite3.connect(database_uri + '?mode=ro', uri=True)
            return
        self.root.mkdir(parents=True, exist_ok=True)
        self.config_path = self.root/'connections.json'
        self.config = load_config(self.config_path)
        self._legacy_scopes={}
        self.attachments = self.root/'attachments'; self.attachments.mkdir(exist_ok=True)
        self.db = sqlite3.connect(self.root/'history.sqlite3')
        self.db.execute('CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, updated REAL, payload TEXT)')
        self.db.execute('CREATE TABLE IF NOT EXISTS prompts (id TEXT PRIMARY KEY, mode TEXT NOT NULL, created REAL NOT NULL, payload TEXT NOT NULL, UNIQUE(mode, payload))')
        if 'name' not in {row[1] for row in self.db.execute('PRAGMA table_info(prompts)')}: self.db.execute("ALTER TABLE prompts ADD COLUMN name TEXT NOT NULL DEFAULT ''")

    @classmethod
    def open_history(cls, root, *, writable=False):
        """Open an existing history database without initializing settings or attachments."""
        if not writable:
            return cls(root, read_only_history=True)
        store = cls.__new__(cls)
        store.root = Path(root)
        uri = (store.root / 'history.sqlite3').absolute().as_uri()
        store.db = sqlite3.connect(uri + '?mode=rw', uri=True)
        return store

    def flush(self):
        temp = self.config_path.with_suffix('.tmp')
        temp.write_text(json.dumps(self.config, indent=2)+'\n', encoding='utf-8')
        temp.replace(self.config_path)

    def connections(self):
        import keyring
        result = {}
        for name, c in self.config['connections'].items():
            result[name] = dict(c)
            result[name].setdefault('_capability_scope',self._legacy_scopes.setdefault(name,uuid.uuid4().hex))
            if c.get('credential_id'):
                try: result[name]['api_key'] = keyring.get_password('Agentnik', c['credential_id']) or ''
                except Exception: result[name]['api_key'] = ''
        return result

    def save_connection(self, name, c, plaintext=False):
        import keyring
        old = self.config['connections'].get(name, {})
        saved = safe_connection(c)
        if c.get('api_key'):
            if plaintext: saved['api_key'] = c['api_key']
            else:
                credential_id = str(uuid.uuid4())
                # Save the secret first; failure leaves the old entry intact.
                keyring.set_password('Agentnik', credential_id, c['api_key'])
                saved['credential_id'] = credential_id
        previous_key=old.get('api_key','')
        if old.get('credential_id'):
            try: previous_key=keyring.get_password('Agentnik',old['credential_id']) or ''
            except Exception: previous_key=None
        old_settings={k:v for k,v in safe_connection(old).items() if k!='_capability_scope'}
        new_settings={k:v for k,v in safe_connection(saved).items() if k!='_capability_scope'}
        changed=(old_settings!=new_settings or previous_key!=c.get('api_key',''))
        saved['_capability_scope']=uuid.uuid4().hex if changed else old.get('_capability_scope',uuid.uuid4().hex)
        if changed:
            from .research_settings import invalidate_capabilities
            invalidate_capabilities(self.config,[old,saved])
        self.config['connections'][name] = saved
        self.flush()
        if old.get('credential_id'):
            try: keyring.delete_password('Agentnik', old['credential_id'])
            except Exception: pass

    def update_connection_settings(self, name, connection):
        """Update metadata without reading, rewriting, or moving credentials."""
        from .core import validate_connections
        from .research_settings import invalidate_capabilities

        old = self.config['connections'][name]
        metadata = validate_connections({'connections': {name: safe_connection(connection)}})[name]
        if metadata['url'] != old['url'] and (old.get('credential_id') or old.get('api_key')):
            raise ValueError('Changing an authenticated endpoint requires replacing or clearing its credential.')
        if metadata == validate_connections({'connections': {name: safe_connection(old)}})[name]:
            return
        updated = {**old, **metadata, '_capability_scope': uuid.uuid4().hex}
        invalidate_capabilities(self.config, [old, updated])
        self.config['connections'][name] = updated
        self.flush()

    def delete_connection(self, name):
        c = self.config['connections'].pop(name)
        from .research_settings import invalidate_capabilities
        invalidate_capabilities(self.config,[c], 'Saved connection removed; verification required')
        self.flush()
        if c.get('credential_id'):
            import keyring
            try: keyring.delete_password('Agentnik', c['credential_id'])
            except Exception: pass

    def web_key(self,ident="ollama-search"):
        backend = next((b for b in self.config.get('web_backends',[]) if b.get('id')==ident),{})
        if backend.get('kind')=='firecrawl-keyless':return ''
        if backend.get('credential_id'):
            import keyring
            try: return keyring.get_password('Agentnik Web',backend['credential_id']) or ''
            except Exception: return ''
        environment={ident:variable for _,variable,ident in SEARCH_PROVIDERS.values()}
        return backend.get('api_key') or os.getenv(environment.get(ident,''),'')

    def save_web_key(self, key='', plaintext=False, remove=False, ident='ollama-search', name=None, kind=None):
        import keyring
        backends = self.config.setdefault('web_backends',[])
        old = next((b for b in backends if b.get('id')==ident),{})
        kind=kind or old.get('kind') or next((kind for kind,(_,_,profile) in SEARCH_PROVIDERS.items() if profile==ident),'ollama')
        if not key and not remove and kind!='firecrawl-keyless':return
        if kind=='firecrawl-keyless' and key:raise ValueError('Keyless Firecrawl does not accept an API key')
        if not remove and kind not in SEARCH_PROVIDERS:raise ValueError('Unsupported search provider')
        if not old and not remove and len(backends)>=5:raise ValueError('At most five saved profiles are supported')
        if key and (len(key)>4096 or any(not 33<=ord(ch)<=126 for ch in key)):raise ValueError('Search credential must be a single visible ASCII token')
        saved = {'id':ident,'kind':kind,'name':name or old.get('name',SEARCH_PROVIDERS.get(kind,('Search',))[0])}
        position=next((i for i,b in enumerate(backends) if b.get('id')==ident),len(backends))
        if key and not remove:
            if plaintext: saved['api_key'] = key
            else:
                credential_ident = str(uuid.uuid4())
                keyring.set_password('Agentnik Web',credential_ident,key)
                saved['credential_id'] = credential_ident
        self.config['web_backends'] = [b for b in backends if b.get('id')!=ident]
        if not remove: self.config['web_backends'].insert(position,saved)
        self.flush()
        if old.get('credential_id'):
            try: keyring.delete_password('Agentnik Web',old['credential_id'])
            except Exception: pass

    def web_backend_specs(self):
        entries=self.config.get('web_backends',[])
        entries=list(entries)
        for kind,(label,variable,ident) in SEARCH_PROVIDERS.items():
            if variable and len(entries)<5 and not any(e.get('id')==ident for e in entries) and os.getenv(variable):
                entries.append({'id':ident,'kind':kind,'name':label+' (environment)'})
        return [dict(id=e['id'],kind=e.get('kind','ollama'),name=e.get('name','Search'),key=self.web_key(e['id'])) for e in entries]

    def new_session(self, mode, name, c):
        return dict(version=3, research_options={'enabled':False,'policy':None}, id=str(uuid.uuid4()), title='New decision' if mode == 'decision' else 'New chat', mode=mode,
                    connection_name=name, connection=safe_connection(c), messages=[], runs=[],
                    form={'state':'', 'json_state':False, 'questions':[], 'images':[]}, draft='', draft_images=[])

    def save(self, session, *, preserve_updated=False):
        data = validate_session(session); data['connection'] = safe_connection(data['connection'])
        if preserve_updated:
            self.db.execute('UPDATE sessions SET payload = ? WHERE id = ?', (json.dumps(data), data['id']))
        else:
            self.db.execute('INSERT OR REPLACE INTO sessions VALUES (?, ?, ?)', (data['id'], time.time(), json.dumps(data)))
        self.db.commit()

    def code_trusted(self, session_id, root, identity):
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='code_project_trust'").fetchone():
            return False
        signature = json.dumps([str(root), *identity])
        row = self.db.execute('SELECT signature FROM code_project_trust WHERE session_id=?', (session_id,)).fetchone()
        return row == (signature,)

    def set_code_trust(self, session_id, root, identity):
        with self.db:
            self.db.execute('CREATE TABLE IF NOT EXISTS code_project_trust (session_id TEXT PRIMARY KEY, signature TEXT NOT NULL)')
            if identity is None:
                self.db.execute('DELETE FROM code_project_trust WHERE session_id=?', (session_id,))
            else:
                signature = json.dumps([str(root), *identity])
                self.db.execute('INSERT OR REPLACE INTO code_project_trust VALUES (?, ?)', (session_id, signature))

    def list_sessions(self, *, mode=None, terminal_session=None):
        return list(self.iter_sessions(mode=mode, terminal_session=terminal_session))

    def iter_sessions(self, *, mode=None, terminal_session=None):
        """Validate records as they are consumed, newest first."""
        query='SELECT id, updated, payload FROM sessions'
        predicates=[];params=[]
        if mode is not None:
            predicates.append("CASE WHEN json_valid(payload) THEN json_extract(payload, '$.mode') END = ?")
            params.append(mode)
        if terminal_session is not None:
            predicates.append("CASE WHEN json_valid(payload) THEN COALESCE(json_extract(payload, '$.coding_terminal_session'), id) END = ?")
            params.append(terminal_session)
        if predicates:query+=' WHERE '+' AND '.join(predicates)
        try:
            rows=self.db.execute(query+' ORDER BY updated DESC',params)
        except sqlite3.OperationalError as exc:
            if not predicates or 'no such function: json_' not in str(exc):raise
            rows=self.db.execute('SELECT id, updated, payload FROM sessions ORDER BY updated DESC')
        try:
            for ident,updated,payload in rows:
                try:
                    session=validate_session(json.loads(payload),ident)
                except (ValueError,TypeError,RecursionError):
                    session={'id':ident,'title':'Unavailable saved session','connection_name':'Stored data preserved; repair or use a compatible Agentnik version',
                             'mode':'chat','_unavailable':True}
                if mode is not None and (session.get('mode')!=mode or session.get('_unavailable')):continue
                if terminal_session is not None and (session.get('_unavailable') or
                        session.get('coding_terminal_session',ident)!=terminal_session):continue
                yield dict(session,updated=updated)
        finally:
            rows.close()

    @staticmethod
    def prompt_json(mode, payload):
        if mode == 'chat':
            data = {'text':payload.get('text',''), 'images':list(payload.get('images',[]))}
            if payload.get('documents'):
                from .document_reader import validate_documents
                data['documents'] = validate_documents(payload['documents'])
        elif mode == 'decision':
            data = {'state':payload.get('state',''), 'json_state':bool(payload.get('json_state',False)), 'questions':payload.get('questions',[]), 'images':list(payload.get('images',[]))}
        else: raise ValueError('Invalid prompt type')
        return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'))

    def prompt_id(self, mode, payload):
        row = self.db.execute('SELECT id FROM prompts WHERE mode=? AND payload=?',(mode,self.prompt_json(mode,payload))).fetchone()
        return row[0] if row else None

    def save_prompt(self, mode, payload, name=""):
        data = self.prompt_json(mode,payload); existing = self.prompt_id(mode,payload)
        if existing: return existing
        ident = str(uuid.uuid4())
        self.db.execute('INSERT INTO prompts (id,mode,created,payload,name) VALUES (?, ?, ?, ?, ?)',(ident,mode,time.time(),data,name)); self.db.commit()
        return ident

    def list_prompts(self, mode=None):
        if mode:
            rows = self.db.execute('SELECT id,mode,payload,name FROM prompts WHERE mode=? ORDER BY created DESC',(mode,))
        else: rows = self.db.execute('SELECT id,mode,payload,name FROM prompts ORDER BY created DESC')
        return [dict(id=ident,mode=kind,payload=json.loads(payload),name=name) for ident,kind,payload,name in rows]

    def delete_prompt(self, ident):
        self.db.execute('DELETE FROM prompts WHERE id=?',(ident,)); self.db.commit(); self.collect_attachments()

    def delete(self, ids):
        self.db.executemany('DELETE FROM sessions WHERE id=?', [(x,) for x in ids]); self.db.commit()
        self.collect_attachments()

    def collect_attachments(self):
        used = set()
        def walk(value):
            if isinstance(value, str): used.add(value)
            elif isinstance(value, list):
                for x in value: walk(x)
            elif isinstance(value, dict):
                for x in value.values(): walk(x)
        sessions=self.list_sessions()
        # Unreadable records may still reference shared images. Retain them.
        if any(s.get('_unavailable') for s in sessions): return
        for session in sessions: walk(session)
        for prompt in self.list_prompts(): walk(prompt)
        for p in self.attachments.iterdir():
            if str(p) not in used and p.is_file(): p.unlink()

    def attach(self, path=None, data=None, suffix='.png'):
        if path:
            path = Path(path); suffix = path.suffix.lower(); data = path.read_bytes()
        if not data: raise ValueError('Empty image')
        target = self.attachments/(hashlib.sha256(data).hexdigest()+suffix)
        if not target.exists(): target.write_bytes(data)
        return str(target)
