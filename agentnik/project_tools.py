"""Bounded project inspection and exact-match patch proposals; never execute metadata."""
import difflib
import hashlib
import json
import os
import re
import tomllib

from .code_limits import FULL_TEXT_BYTES,PATCH_FILE_BYTES,RANGE_TEXT_BYTES,PATCH_TEXT_BYTES
MAX_FILE=PATCH_FILE_BYTES
PATCH_PREVIEW_BYTES=4096
PATCH_PREVIEW_LINES=12


class ProjectToolError(ValueError):
    pass


class PatchRecovery(ProjectToolError):
    def __init__(self, message, **recovery):
        super().__init__(message)
        self.result={'error':message,'changed':False,**recovery}


class ProjectTools:
    def __init__(self,files):self.files=files;self.views={}

    def read_range(self,path,start_line,end_line):
        if any(not isinstance(n,str) or not re.fullmatch(r'[1-9][0-9]{0,7}',n) for n in (start_line,end_line)):raise ProjectToolError('Line numbers must be positive decimal strings')
        start,end=int(start_line),int(end_line)
        if end<start or end-start>=1000:raise ProjectToolError('Request an inclusive range of at most 1000 lines')
        text=self.files.read(path,remember=False,max_bytes=MAX_FILE);lines=text.splitlines(True)
        if start>len(lines):raise ProjectToolError('Start line is beyond the end of the file')
        rows=[];size=0;position=sum(map(len,lines[:start-1]));begin=position
        for number in range(start,min(end,len(lines))+1):
            line=lines[number-1];length=len(line.encode())
            if size+length>RANGE_TEXT_BYTES:
                if not rows:raise ProjectToolError('One line exceeds the 64 KB range budget')
                break
            rows.append({'line':number,'text':line});size+=length;position+=len(line)
        digest=hashlib.sha256(text.encode()).hexdigest();key=str(self.files.path(path))
        self.remember_range(key,digest,begin,position)
        last=rows[-1]['line']
        return {'path':path,'start_line':start,'end_line':last,'total_lines':len(lines),'lines':rows,'snapshot':digest,'truncated':last<min(end,len(lines)),'next_line':last+1 if last<len(lines) else None}

    def remember_range(self,key,digest,begin,position):
        if begin>=position:return
        old=self.views.get(key,{})
        ranges=old.get('ranges',[]) if old.get('hash')==digest else []
        ranges=sorted([*ranges,(begin,position)]);merged=[]
        for left,right in ranges:
            if merged and left<=merged[-1][1]:merged[-1]=(merged[-1][0],max(right,merged[-1][1]))
            else:merged.append((left,right))
        self.views[key]={'hash':digest,'ranges':merged[-32:]}

    def patch(self,path,old_text,new_text):
        if not old_text or old_text==new_text or any(not isinstance(v,str) or len(v.encode())>PATCH_TEXT_BYTES or '\x00' in v for v in (old_text,new_text)):raise ProjectToolError('Supply different old/new UTF-8 text of at most 64 KB, with a nonempty exact old match')
        target=self.files.path(path);text=self.files.read(path,remember=False,max_bytes=MAX_FILE);digest=hashlib.sha256(text.encode()).hexdigest()
        index=text.find(old_text)
        if index<0 or text.find(old_text,index+1)>=0:
            anchor=next((line.strip()[:120] for line in old_text.splitlines() if line.strip()),'')
            anchor=anchor.encode('utf-8')[:256].decode('utf-8',errors='ignore')
            if anchor and len(text.encode('utf-8'))<=FULL_TEXT_BYTES:
                action={'tool':'search_file','arguments':{'path':path,'query':anchor}}
            else:
                offset=text.find(anchor) if anchor else 0
                line=text.count('\n',0,max(0,offset))+1
                action={'tool':'read_file_range','arguments':{'path':path,'start_line':str(line),'end_line':str(line+29)}}
            message=('Old text was not found. No edit was made. Use the next call to locate the target, then copy the exact current text.'
                     if index<0 else 'Old text matches more than once. No edit was made. Locate the intended occurrence and read enough surrounding text to make the match unique.')
            raise PatchRecovery(message,path=path,next_call=action)
        view=self.views.get(str(target),{})
        seen=self.files.observed.get(str(target))==digest or (view.get('hash')==digest and any(left<=index and index+len(old_text)<=right for left,right in view.get('ranges',[])))
        if not seen:
            end=index+len(old_text)
            preview,(left,right)=self.patch_preview(text,index,end-1)
            self.remember_range(str(target),digest,left,right)
            if right>=end:
                guidance={'next_tool':'apply_patch',
                          'notice':'The returned lines count as a read of this snapshot. Review them, then resubmit the patch with path, old_text, and new_text.'}
            else:
                start_line=preview['start_line']+len(preview['lines'])
                guidance={'next_call':{'tool':'read_file_range','arguments':{'path':path,'start_line':str(start_line),
                          'end_line':str(min(start_line+999,text.count('\n',0,end-1)+1))}},
                          'notice':'The preview does not cover the entire target. Read the remaining target lines before patching.'}
            raise PatchRecovery('The matching region was not read at its current version. No edit was made.',
                                path=path,snapshot=digest,current_region=preview,**guidance)
        content=text[:index]+new_text+text[index+len(old_text):]
        if len(content.encode())>MAX_FILE:raise ProjectToolError('Patched file exceeds the 10 MB budget')
        # Diff only the affected lines. Comparing the whole file can turn a tiny
        # edit in a repetitive large file into a multi-megabyte diff.
        start=text.rfind('\n',0,index)+1;end=text.find('\n',index+len(old_text))
        end=len(text) if end<0 else end+1
        before=text[start:end];after=text[start:index]+new_text+text[index+len(old_text):end]
        offset=text.count('\n',0,start)
        diff=''.join(line if line.endswith('\n') else line+'\n\\ No newline at end of file\n' for line in difflib.unified_diff(before.splitlines(True),after.splitlines(True),fromfile='a/'+path,tofile='b/'+path,n=0))
        diff=re.sub(r'^@@ -(\d+)(,\d+)? \+(\d+)(,\d+)? @@',lambda match:'@@ -'+str(int(match[1])+offset)+(match[2] or '')+' +'+str(int(match[3])+offset)+(match[4] or '')+' @@',diff,flags=re.MULTILINE)
        if len(diff.encode())>300000:raise ProjectToolError('Patch diff exceeds the activity budget')
        return {'operation':'apply_patch','path':path,'content':content,'base':digest,'diff':diff,'cwd':str(self.files.root),'max_bytes':MAX_FILE,
                'edit_start':index,'edit_end':index+len(old_text),'replacement_length':len(new_text)}

    @staticmethod
    def patch_preview(text, start, end):
        """Show only complete lines, bounded even for very large replacements."""
        first=text.rfind('\n',0,start)+1
        number=text.count('\n',0,first)+1
        rows=[];size=0;position=first
        while position<len(text) and position<=end and len(rows)<PATCH_PREVIEW_LINES:
            stop=text.find('\n',position)
            stop=len(text) if stop<0 else stop+1
            if stop-position>PATCH_PREVIEW_BYTES-size:break
            line=text[position:stop];length=len(line.encode('utf-8'))
            if size+length>PATCH_PREVIEW_BYTES:break
            rows.append({'line':number+len(rows),'text':line})
            position=stop;size+=length
        preview={'start_line':number,'lines':rows,'truncated':position<len(text) and position<=end}
        return preview,(first,position)

    def apply_patch(self, proposal, check=lambda:None):
        path=proposal['path'];key=str(self.files.path(path));base=proposal['base']
        full_read=self.files.observed.get(key)==base
        view=self.views.get(key,{})
        ranges=view.get('ranges',[]) if view.get('hash')==base else []
        self.files.apply(proposal,check)
        content=proposal['content'];digest=hashlib.sha256(content.encode('utf-8')).hexdigest()
        start,end=proposal['edit_start'],proposal['edit_end']
        replacement_end=start+proposal['replacement_length'];delta=replacement_end-end
        if full_read:
            # Carry the full read as patch coverage only, not write_file authority.
            self.views[key]={'hash':digest,'ranges':[(0,len(content))]}
        elif ranges:
            shifted=[]
            for left,right in ranges:
                if right<=start:shifted.append((left,right))
                elif left>=end:shifted.append((left+delta,right+delta))
                else:shifted.append((left,right+delta))
            self.views[key]={'hash':digest,'ranges':shifted}
        preview,_=self.patch_preview(content,start,max(start,replacement_end-1))
        return {'applied':True,'path':path,'snapshot':digest,'updated_region':preview}

    def overview(self,check=lambda:None):
        root=self.files.root;pending=[(root,0)];entries=0;files=0;extensions={};sample=[];directories=[];incomplete=False
        while pending and entries<500:
            directory,depth=pending.pop();check()
            try:iterator=os.scandir(directory)
            except OSError:incomplete=True;continue
            with iterator:
                for item in iterator:
                    check();entries+=1
                    if entries>500:incomplete=True;break
                    relative=os.path.relpath(item.path,root)
                    try:target=self.files.path(relative)
                    except (OSError,ValueError):continue
                    if item.is_dir(follow_symlinks=False):
                        if depth==0 and len(directories)<20:directories.append(item.name[:100])
                        if depth<3:pending.append((target,depth+1))
                        else:incomplete=True
                    elif item.is_file(follow_symlinks=False):
                        files+=1;extension=target.suffix.lower() or '(none)';extensions[extension]=extensions.get(extension,0)+1
                        if len(sample)<40:sample.append(relative[:160])
        incomplete=incomplete or bool(pending)
        manifests=[];dependencies=set();scripts=set();tests=[]
        for name in ('pyproject.toml','package.json','requirements.txt','Cargo.toml','go.mod','pytest.ini','tox.ini','setup.cfg'):
            check()
            if not (root/name).is_file():continue
            try:
                text=self.files.read(name,remember=False);manifests.append(name)
                if name in ('pyproject.toml','Cargo.toml'):
                    data=tomllib.loads(text)
                    if name=='pyproject.toml':
                        project=data.get('project',{});requirements=project.get('dependencies',[])
                        if isinstance(requirements,list):
                            for entry in requirements[:80]:
                                match=re.match(r'[A-Za-z0-9_.-]+',entry) if isinstance(entry,str) else None
                                if match:dependencies.add(match.group()[:100])
                        for field in ('scripts','gui-scripts'):
                            values=project.get(field,{})
                            if isinstance(values,dict):scripts.update(str(k)[:100] for k in list(values)[:20])
                        if 'pytest' in data.get('tool',{}):tests.append('pyproject.toml: tool.pytest')
                    elif isinstance(data.get('dependencies'),dict):dependencies.update(str(k)[:100] for k in list(data['dependencies'])[:80])
                elif name=='package.json':
                    data=json.loads(text)
                    for field in ('dependencies','devDependencies'):
                        values=data.get(field,{})
                        if isinstance(values,dict):dependencies.update(str(k)[:100] for k in list(values)[:80])
                    values=data.get('scripts',{})
                    if isinstance(values,dict):
                        scripts.update(str(k)[:100] for k in list(values)[:20])
                        if 'test' in values:tests.append('package.json: test script')
                elif name=='requirements.txt':
                    for line in text.splitlines()[:100]:
                        match=re.match(r'[A-Za-z0-9_.-]+',line)
                        if match and '://' not in line:dependencies.add(match.group()[:100])
                if name in ('pytest.ini','tox.ini'):tests.append(name)
            except (OSError,ValueError,TypeError,AttributeError):incomplete=True
        for name in ('tests','test','__tests__'):
            try:
                if self.files.path(name).is_dir():tests.append(name+'/')
            except (OSError,ValueError):pass
        languages={'.py':'Python','.js':'JavaScript','.jsx':'JavaScript','.ts':'TypeScript','.tsx':'TypeScript','.rs':'Rust','.go':'Go','.cs':'C#','.java':'Java','.cpp':'C++','.c':'C'}
        counts={}
        for suffix,count in extensions.items():
            if suffix in languages:counts[languages[suffix]]=counts.get(languages[suffix],0)+count
        return {'files_scanned':files,'entries_scanned':min(entries,500),'incomplete':incomplete,'languages':counts,'top_directories':sorted(directories),'sample_files':sorted(sample),'manifests':manifests,'dependency_names':sorted(dependencies)[:40],'script_or_entry_point_names':sorted(scripts)[:20],'test_configuration':tests,'notice':'Bounded inventory only; metadata was not executed and test commands were not validated.'}
