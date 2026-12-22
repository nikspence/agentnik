"""Bounded coding notes and temporary tool-output artifacts."""
import re

MAX_NOTES = 32
MAX_NOTE_CHARS = 4000
MAX_NOTE_NAME = 80
NOTE_NAME_HELP = (f'Use a nonblank name of up to {MAX_NOTE_NAME} characters with only ASCII letters, '
                  'digits, spaces, periods, underscores or hyphens.')
MAX_ARTIFACTS = 32
MAX_ARTIFACT_CHARS = 200_000
MAX_MCP_ARTIFACT_CHARS = 16_000_000
MAX_ARTIFACT_TOTAL_CHARS = 24_000_000


def validate_notes(notes):
    if not isinstance(notes, dict):
        raise ValueError('Working notes must be a JSON object mapping names to text.')
    if len(notes) > MAX_NOTES:
        raise ValueError(f'This would create {len(notes)} working notes. A session allows {MAX_NOTES}. '
                         'Check existing notes and update a related one instead.')
    for name, text in notes.items():
        if not isinstance(name, str) or len(name) > MAX_NOTE_NAME or not name.strip() or not re.fullmatch(r'[A-Za-z0-9_. -]+', name):
            raise ValueError('Invalid working note name. ' + NOTE_NAME_HELP)
        if not isinstance(text, str):
            raise ValueError('Working note text must be a string.')
        if len(text) > MAX_NOTE_CHARS:
            excess = len(text) - MAX_NOTE_CHARS
            unit = 'character' if excess == 1 else 'characters'
            raise ValueError(f'Working note has {len(text)} characters. The maximum is {MAX_NOTE_CHARS}. '
                             f'Remove at least {excess} {unit} or split it into separately named notes.')
    return dict(notes)


class Artifacts:
    def __init__(self):
        self.items = {}
        self.next_id = 1
        self.total_chars = 0

    def clear(self):
        self.items.clear();self.total_chars=0

    def add(self, text, kind):
        maximum=MAX_MCP_ARTIFACT_CHARS if kind=='mcp_result' else MAX_ARTIFACT_CHARS
        if not isinstance(text, str) or len(text) > maximum or self.total_chars+len(text)>MAX_ARTIFACT_TOTAL_CHARS or len(self.items) >= MAX_ARTIFACTS:
            raise ValueError('Artifact storage limit reached')
        ident = 'A' + str(self.next_id); self.next_id += 1
        self.items[ident] = {'text':text, 'kind':kind}
        self.total_chars+=len(text)
        return {'id':ident, 'kind':kind, 'characters':len(text), 'preview':text[:500]}

    def read(self, ident, start, length):
        if ident not in self.items or not start.isdecimal() or not length.isdecimal():
            raise ValueError('Invalid artifact reference or range')
        start, length = int(start), int(length)
        if start < 0 or not 1 <= length <= 8000:
            raise ValueError('Artifact range must use a nonnegative offset and length 1–8000')
        text = self.items[ident]['text']
        return {'id':ident, 'offset':start, 'text':text[start:start+length], 'next_offset':min(len(text), start+length), 'characters':len(text)}

    def search(self, ident, query):
        if ident not in self.items or not query or len(query) > 200:
            raise ValueError('Invalid artifact reference or query')
        text=self.items[ident]['text'];matches=[];offset=0
        while len(matches)<20:
            index=text.find(query,offset)
            if index<0:break
            matches.append({'offset':index,'excerpt':text[max(0,index-80):min(len(text),index+len(query)+80)]})
            offset=index+len(query)
        return {'id':ident,'matches':matches,'more':text.find(query,offset)>=0}
