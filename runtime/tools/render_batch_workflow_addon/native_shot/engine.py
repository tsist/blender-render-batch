# SPDX-License-Identifier: GPL-3.0-or-later
"""Motion Light. Each independent Vulkan worker owns geometry, lights and a lazy FP32 film."""
from pathlib import Path
import contextlib, hashlib, json, mmap, os, struct, subprocess, threading, uuid
import numpy as np
import ctypes
import time
from . import stage

# Use Windows' SHA-256 implementation for large arrays. Same digest as hashlib
# on both sides of the Blender boundary, even when bundled OpenSSL is slow.
def _system_hash():
    lib=ctypes.WinDLL('bcrypt')
    handle=ctypes.c_void_p()
    if lib.BCryptOpenAlgorithmProvider(ctypes.byref(handle),'SHA256',None,0):return None
    fn=lib.BCryptHash
    P,U=ctypes.c_void_p,ctypes.c_ulong
    fn.argtypes=[P,P,U,P,U,P,U]
    def compute(a):
        result=ctypes.create_string_buffer(32)
        if fn(handle,None,0,a.ctypes.data,a.nbytes,result,32):raise RuntimeError('SHA-256 failed')
        return result.raw.hex()
    if compute(np.arange(64,dtype='u1'))!=hashlib.sha256(bytes(range(64))).hexdigest():
        raise RuntimeError('SHA-256 API mismatch')
    return compute
_large_sha=_system_hash() if os.name=='nt' else None

ROOT = Path(__file__).resolve().parent
PROGRAMS = {
    "bin": "94c7dff00690a52a9f68a514a25b79a215535dc1ed4abcabacc5d7b875370faa",
    "textured": "4619a09503cdc501ccc12c6882d9433b91776888484808c8ad289bfba108e707",
}
PROGRAM = PROGRAMS["bin"]
FILES = ("atelier.exe", "gather.dll", "geometry.frag.spv", "geometry.vert.spv",
         "shade.spv", "shadow.vert.spv")


def checked_build(textured):
    variant = "textured" if textured else "bin"
    directory = ROOT / "kernel" / variant
    try:
        hashes = [sha((directory / name).read_bytes()) for name in FILES]
    except OSError as exc:
        raise RuntimeError("Native Shot kernel file unavailable. Reinstall the complete extension.") from exc
    if sha("".join(hashes).encode("ascii")) != PROGRAMS[variant]:
        raise RuntimeError("Native Shot kernel mismatch. Reinstall the complete extension.")
    return directory


HIDDEN = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
PARTS = stage.PARTS
DEFAULTS = dict(key=[-.65,-.73,.68], power=1., fill=[.0,.38,.72], fill_parts=1<<4,
                environment=.7, env_parts=1<<5, threshold=.16, ink=.84,through=.66,eye_shadow=.45)
class Textured:
    def __init__(self,vertices,atlas):
        self.vertices=np.ascontiguousarray(vertices,dtype='<f4')
        self.atlas=np.ascontiguousarray(atlas,dtype='<u4')
        t=self.atlas
        if t.ndim!=1 or not 1<=len(t)<=30*1024**2 or not 1<=int(t[0])<=64 or 3*int(t[0])+1>len(t):
            raise ValueError('Invalid texture directory')
        for i in range(1,1+3*int(t[0]),3):
            start,w,h=map(int,t[i:i+3])
            if min(w,h)<1 or max(w,h)>8192 or start+w*h>len(t):raise ValueError('Bad atlas bounds')
        b=self.vertices[:,8].reshape(-1,3)
        ix=b[b.min(1)<0]
        if not ((ix>=-int(t[0])) & (ix<0) & (ix%1==0) & (ix==ix[:,:1])).all():
            raise ValueError('Invalid per-triangle UV binding')
    def __len__(self):return len(self.vertices)

def sha(data):
    if isinstance(data,Textured):
        return GeometryIndex(data.vertices,sha(data.atlas)).token()
    if _large_sha and isinstance(data,np.ndarray) and data.flags.c_contiguous and 32768<data.nbytes<2**32:
        return _large_sha(data)
    return hashlib.sha256(data).hexdigest()

# Each immutable leaf starts and ends at triangle boundaries. Identical
# content has the same ID, regardless of upload order or the edit history.
class GeometryIndex:
    batch=12288
    def __init__(self,vertices,atlas_id):
        self.size=len(vertices)
        self.header=b'mesh+uv-v2:'+struct.pack('<II',self.size,self.batch)+bytes.fromhex(atlas_id)
        count=(self.size+self.batch-1)//self.batch
        self.hashes=[None]*count
        self.lo=np.empty((count,3),'d')
        self.hi=np.empty_like(self.lo)
        self.update(vertices,[(0,self.size)])
    def update(self,vertices,ranges):
        for k in sorted({i for p,n in ranges for i in range(p//self.batch,(p+n-1)//self.batch+1)}):
            a=vertices[k*self.batch:(k+1)*self.batch]
            self.hashes[k]=bytes.fromhex(sha(a))
            for j in range(3):
                self.lo[k,j]=a[:,j].min()
                self.hi[k,j]=a[:,j].max()
    def token(self):
        return sha(self.header+b''.join(self.hashes))
    def bounds(self):
        lo=self.lo.min(0)
        hi=self.hi.max(0)
        return (lo+hi)*.5,max(.01,float(np.linalg.norm(hi-lo))*.525)

def canonical(d):
    return json.dumps(d,allow_nan=False,sort_keys=True,separators=(',',':'))

def sample_count(grid,stable):
    return grid*grid*(2 if stable and grid==4 else 1)

def pattern(grid,stable):
    # A fixed quincunx subset of the 8x8 grid. Both axes have eight phases.
    if stable and grid==4:
        return [((x+.5)/8-.5,(y+.5)/8-.5) for y in range(8) for x in range(8) if (x+y)%2]
    return [((x+.5)/grid-.5,(y+.5)/grid-.5) for y in range(grid) for x in range(grid)]

def resolved(center,grid):
    return center if grid==1 else sha((center+':resolve-dual-v1:'+str(grid)).encode())

def settings(data):
    if set(data)!=set(DEFAULTS): raise ValueError("Unknown or missing light parameters")
    x=json.loads(canonical(data))
    for key in ('key','fill'):
        a=np.asarray(x[key],dtype='f')
        if a.shape!=(3,) or not np.isfinite(a).all() or a.max()>32 or a.min()<(-32 if key=='key' else 0):
            raise ValueError(key)
        x[key]=[float(t) for t in x[key]]
    if np.linalg.norm(x['key']) < 1e-4: raise ValueError("Key vector has zero length")
    for key in ('fill_parts','env_parts'):
        if type(x[key])!=int or not 0<=x[key]<1<<len(PARTS) or x[key]&1:raise ValueError(key)
    for key,lo,hi in [('power',0.,16.),('environment',0.,8.),('threshold',-.95,.95),('ink',0.,1.),('through',0.,1.),('eye_shadow',0.,1.)]:
        if not lo<=x[key]<=hi:raise ValueError(key)
    return x

def merge(base, manual, changes):
    """Three-way merge into a new value. No live Blender data are modified."""
    original=settings(base)
    result=settings(manual)
    wish=settings(dict(original,**changes))
    conflicts=[]
    for k in changes:
        if wish[k]==original[k]: continue
        if result[k]!=original[k] and result[k]!=wish[k]: conflicts.append(k)
        else: result[k]=wish[k]
    return result,sorted(conflicts)

def constants(scene, lights, depth=False):
    x=settings(lights)
    vp=np.asarray(scene['vp'],dtype='<f4').reshape(4,4)
    v=np.array(scene['view'],dtype='<f4')
    if v.shape!=(3,) or not np.isfinite(v).all() or np.linalg.norm(v)<1e-4 or not np.isfinite(vp).all():
        raise ValueError('Bad camera')
    local=np.asarray(scene['world_to_head'])@np.asarray(scene.get('face_key',x['key']))
    local/=max(1e-8,np.linalg.norm(local))
    # Keep the 128-byte push constant layout portable. All packed integers fit a float.
    az=np.arctan2(local[0],-local[1])/np.pi
    pose=1+round((az+1)*4095)+8192*round((local[2]+1)*1023)
    style=sum(round(x[k]*255) << (8*i) for i,k in enumerate(('ink','through','eye_shadow')))
    # 17 low bits for fill regions, 7 high bits for the evaluated lid closure.
    closure=scene['blink']
    if not 0.<=closure<=1.:raise ValueError('Invalid eyelid weight')
    fill=x['fill_parts'] | ((127 if closure==1. else int(closure*127))<<17)
    return vp.T.tobytes()+struct.pack('<16f',*x['key'],x['power'],*x['fill'],fill,
          x['environment'],x['threshold'],style,-pose if depth else pose,*v,x['env_parts'])

class Worker:
    def __init__(self,w,h,*,display=None,shadow_size=2048,textured=False):
        BIN = checked_build(textured)
        self.textured = textured
        if type(shadow_size)!=int or shadow_size not in (2048,4096):raise ValueError('Invalid shadow resolution')
        self.shadow_size=shadow_size
        if not (16<=w<=4096 and 16<=h<=4096):raise ValueError('Resolution out of range')
        self.w,self.h=w,h
        self.display=display
        if display is not None and display.capacity!=w*h*4:raise ValueError('Viewport size mismatch')
        self.revision=0
        self.light_block=None
        self.basis=None
        self.geometry=None
        self.atlas_id=None
        self.overlay=0
        self.count=0
        self.lock=threading.RLock()
        name='Local\\FirstLight_'+uuid.uuid4().hex
        self.mem=mmap.mmap(-1,w*h*4,tagname=name)
        self.proc=None
        try:
            self.pipeline=[sha((BIN/f).read_bytes()) for f in ('atelier.exe','geometry.vert.spv','geometry.frag.spv','shadow.vert.spv')]
            self.shader=sha((BIN/'shade.spv').read_bytes())
            argv=[str(BIN/'atelier.exe'),str(w),str(h),name]
            self.pipeline.append(str(shadow_size))
            argv.extend((display.name if display is not None else '-',str(shadow_size)))
            # Standalone renders must not inherit debug file output or external display flags.
            env = {k: v for k, v in os.environ.items() if k.upper() not in {"PULSE_STATS", "WORK_DIRECT"}}
            self.proc=subprocess.Popen(argv, cwd=BIN, env=env,
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=None,creationflags=HIDDEN)
            greeting=self._line()
            if not greeting.startswith('READY '): raise RuntimeError(greeting)
            self.device=greeting[6:]
        except BaseException:
            self.close()
            raise
    def _line(self):
        s=self.proc.stdout.readline(1024)
        if not s.endswith(b'\n'):raise RuntimeError('Vulkan worker failed. Check NVIDIA Vulkan 1.3 support, driver, GPU memory and the system console.')
        return s.decode('utf8','replace').strip()
    def _send(self,*args):
        for a in args:self.proc.stdin.write(a)
        self.proc.stdin.flush()
        return self._line()
    def upload(self,mesh):
        textured=isinstance(mesh,Textured)
        if textured != self.textured:raise ValueError("Geometry/worker mismatch")
        a=mesh.vertices if textured else np.ascontiguousarray(mesh,dtype='<f4')
        if a.ndim!=2 or a.shape[1]!=10 or not len(a) or len(a)%3 or not np.isfinite(a).all():
            raise ValueError('Expected a finite array of triangle corners [N,10]')
        if not ((a[:,9]>=1)&(a[:,9]<len(PARTS))&(a[:,9]%1==0)).all():raise ValueError('Part out of range')
        if not (a[:,9].reshape(-1,3)==a[::3,9:10]).all():raise ValueError('Mixed part IDs on a triangle')
        if not textured and (a[:,8]<0).any():raise ValueError('Missing atlas')
        index=GeometryIndex(a,sha(mesh.atlas)) if textured else None
        digest=index.token() if textured else sha(a)
        with self.lock:
            if self.geometry!=digest:
                self.basis=None
                self.geometry=None
                if textured:
                    t=mesh.atlas
                    tid=sha(t)
                    if tid!=self.atlas_id:
                        self.atlas_id=None
                        if self._send(struct.pack('<cI',b'T',len(t)),memoryview(t).cast('B'))!=f'T {len(t)}':
                            raise RuntimeError('Texture upload failed')
                        self.atlas_id=tid
                answer=self._send(struct.pack('<cI',b'M',len(a)),memoryview(a).cast('B'))
                if answer!=f'M {len(a)}':raise RuntimeError(answer)
                self.count=len(a)
                self.index=index
                self._shadow=a.copy() if textured else None
                self.bounds=index.bounds() if index else stage.bounds(a)
                self.overlay=0
                self.geometry=digest
            self._texture=mesh.atlas if textured else None
            return digest
    def _replace_ranges(self,previous,mesh,spans):
        """Private Stream path. Only accept a bound, immutable atlas and complete dirty set."""
        with self.lock:
            if not previous or self.geometry!=previous or self.count!=len(mesh):
                raise ValueError('Partial update has wrong base')
            if not spans or self._shadow is None or mesh.atlas is not self._texture or mesh.atlas.flags.writeable:
                raise ValueError('Missing updates or different texture binding')
            end=0
            for start,n in spans:
                if start<end or start+n>self.count or n<=0 or n%3 or start%3:
                    raise ValueError('Invalid update range')
                if not np.array_equal(self._shadow[end:start].view('u4'),mesh.vertices[end:start].view('u4')):
                    raise ValueError('Incomplete update')
                end=start+n
            if not np.array_equal(self._shadow[end:].view('u4'),mesh.vertices[end:].view('u4')):
                raise ValueError('Incomplete update')
            return self.patch(previous,[(i,mesh.vertices[i:i+n]) for i,n in spans])

    def patch(self,previous,updates):
        """Replace only supplied triangle spans, never trust an unchecked host mesh.
        Validate the whole transaction before the first write. A transport failure
        unbinds the scene and requires a full upload.
        """
        return self._patch(previous,updates,private=False)
    def _patch(self,previous,updates,*,private):
        with self.lock:
            if not previous or self.geometry!=previous or self._shadow is None:
                raise ValueError('Update base mismatch or untextured geometry')
            end=0
            edits=[]
            for start,rows in updates:
                if private:
                    if rows.flags.writeable or not rows.flags.c_contiguous or rows.dtype!=np.float32:
                        raise ValueError('Private edits require an immutable float32 span')
                    a=rows
                else:a=np.array(rows,dtype='<f4',order='C',copy=True)
                if (type(start)!=int or start<end or start%3 or a.ndim!=2 or a.shape[1]!=10 or
                    not len(a) or len(a)%3 or start+len(a)>self.count or not np.isfinite(a).all()):
                    raise ValueError('Invalid triangle patch')
                end=start+len(a)
                if not private:
                    parts=a[:,9].reshape(-1,3)
                    if not ((parts>=1)&(parts<len(PARTS))&(parts%1==0)&(parts==parts[:,:1])).all():
                        raise ValueError('Invalid patched part')
                    if a[:,8].min()<0:Textured(a,self._texture)
                if private or not np.array_equal(a.view('u4'),self._shadow[start:end].view('u4')):
                    edits.append((start,a))
            if not edits:return 0
            self.geometry=self.basis=None
            capacity=(self.w*self.h*4//120)*3
            for start,a in edits:
                self._shadow[start:start+len(a)]=a
                for idx in range(0,len(a),capacity):
                    piece=a[idx:idx+capacity]
                    count,offset=len(piece),start+idx
                    self.mem[:piece.nbytes]=memoryview(piece).cast('B')
                    if self._send(struct.pack('<cII',b'U',offset,count))!=f'U {offset} {count}':
                        raise RuntimeError('Geometry range upload rejected')
            self.index.update(self._shadow,[(p,len(v)) for p,v in edits])
            self.bounds=self.index.bounds()
            self.geometry=self.index.token()
            return sum(len(v) for _,v in edits)
    def region_stats(self):
        with self.lock:
            reply=self._send(b'J').split()
            if len(reply)!=3 or reply[0]!='J':raise RuntimeError('Invalid partial shadow statistics')
            return list(map(int,reply[1:]))
    def _prepare(self,scene,lights,depth,expected,bind=True):
        if self.geometry is None:raise RuntimeError('Upload a mesh before rendering')
        if scene.get('shadow_size',self.shadow_size)!=self.shadow_size:raise ValueError('Shadow map size mismatch')
        x=lights if lights is not None else scene['lights']
        pc=constants(scene,x,depth)
        block=stage.pack(scene,self.bounds,x)
        with self.lock:
            if scene.get('geometry')!=self.geometry:raise ValueError('Scene geometry changed')
            overlay=scene['overlay']
            if type(overlay)!=int or not 0<=overlay<=self.count or overlay%3:raise ValueError('Invalid fringe range')
            state=sha(pc+block+canonical([self.geometry,self.pipeline,self.shader,self.w,self.h,scene['frame'],scene['camera'],overlay]).encode())
            if expected is not None and expected!=state:raise ValueError('Stale scene revision')
            if bind:self._bind(block)
            else:self._pending=block
            if self.overlay!=overlay:
                self.basis=None
                if self._send(struct.pack('<cI',b'V',overlay))!=f'V {overlay}':raise RuntimeError('Overlay rejected')
                self.overlay=overlay
            return pc,state
    def _bind(self,block):
        if block!=self.light_block:
            if len(block)!=2048 or self._send(b'L',block)!='L OK':raise RuntimeError('Stage update failed')
            self.light_block=block
    def shadow_counts(self):
        with self.lock:
            reply=self._send(b'C').split()
            if len(reply)!=10 or reply[0]!='C':raise RuntimeError('Invalid shadow counters')
            return list(map(int,reply[1:]))
    def _pixels(self,borrow):
        if self.display is None:pixels=np.ndarray((self.h,self.w,4),np.uint8,buffer=self.mem)
        else:pixels=self.display.image(self.h,self.w)
        return pixels if borrow else pixels.copy()
    def render(self,scene,lights=None,*,depth=False,expected=None,borrow=False):
        with self.lock:
            pc,state=self._prepare(scene,lights,depth,expected)
            return self._draw(scene,pc,state,depth,borrow)
    def _draw(self,scene,pc,state,depth,borrow):
        seq=self.revision+1
        if self.display is not None:self.display.invalidate()
        reply=self._send(struct.pack('<cI',b'R',seq),pc).split()
        if len(reply)!=3 or reply[:2]!=['R',str(seq)]:raise RuntimeError(f'Unexpected frame {reply}')
        self.revision=seq
        pixels=self._pixels(borrow)
        return pixels,dict(sequence=seq,state=state,frame=scene['frame'],camera=scene['camera'],
                 geometry=self.geometry,shader=self.shader,worker_ms=float(reply[2]),depth=depth)
    def relight(self,scene,grid=4,*,expected=None,borrow=False,defer=None):
        """Exact subpixel relight for gain, color and ink. Rebuild on spatial edits."""
        if type(grid)!=int or not 1<=grid<=8:raise ValueError('Invalid grid')
        started=time.perf_counter()
        with self.lock:
            pc,center=self._prepare(scene,None,False,None,False)
            state=resolved(center,grid)
            if expected is not None and expected!=state:raise ValueError('Stale scene revision')
            stage_data=scene.get('stage',{})
            sources=stage_data.get('lights',[])
            block=np.frombuffer(self._pending,'<f4').reshape(128,4).copy()
            basis_pc=bytearray(pc)
            # Normalize linear parameters directly in the same GPU layout. Do not
            # include trial gains in the cache key or mutate the authored data.
            styl=int(struct.unpack_from('<f',pc,104)[0])
            struct.pack_into('<f',basis_pc,104,float(styl|255))
            scales=np.ones((2,3),'f')
            gains=block[60,:2].copy()
            count=sample_count(grid,block[0,3]>0)
            block[60,:2]=1.
            active=[]
            for i,name in enumerate(('Key','Rim')):
                group=[j for j,x in enumerate(sources) if x['group']==name]
                if len(group)==1:
                    j=group[0]; active.append(j)
                    rgba=block[10+j*6]
                    scales[i]=rgba[:3]*rgba[3]
                    rgba[:]=1.
            scales*=gains[:,None]
            signature=sha(bytes(basis_pc)+block.tobytes()+canonical([self.geometry,self.shader,
                scene['frame'],scene['camera'],scene['overlay']]).encode())
            hit=self.basis==(signature,grid)
            if not hit and expected is None and defer is not None and defer(state):
                self._bind(self._pending)
                raw,meta=self._draw(scene,pc,center,False,borrow)
                meta.update(settled=False,samples=1,requested=state)
                return raw,meta
            build_ms=0.
            if not hit:
                s=json.loads(canonical(scene))
                s['lights']['ink']=1.
                s['group_gain']=[1.,1.]
                for j in active:s['stage']['lights'][j].update(color=[1.,1.,1.],power=1.)
                _,stats=self.film(s,grid,planes=())
                build_ms=stats['worker_ms']
                self.basis=(signature,grid)
            block.fill(0.)
            block[60:62,:3]=scales
            block[62,:2]=(1./count,(styl&255)/255.)
            self._bind(block.tobytes())
            self.revision+=1
            if self.display is not None:self.display.invalidate()
            reply=self._send(struct.pack('<cI',b'Z',self.revision),pc).split()
            if len(reply)!=3 or reply[:2]!=['Z',str(self.revision)]:raise RuntimeError('Film resolve failed')
            pixels=self._pixels(borrow)
            return pixels,dict(sequence=self.revision,state=state,frame=scene['frame'],camera=scene['camera'],
                    geometry=self.geometry,shader=self.shader,worker_ms=build_ms+float(reply[2]),depth=False,
                    hit=hit,samples=count,center=center,total_ms=(time.perf_counter()-started)*1000)
    def film(self,scene,grid=4,*,expected=None,planes=stage.PLANES,progress=None):
        """Accumulate in device memory, then read selected planes without quantization."""
        if type(grid)!=int or not 1<=grid<=8:raise ValueError('Use a 1 to 8 square grid')
        if self.w*self.h>4096*2160:raise ValueError('Film limited to 4K')
        if set(planes)-set(stage.PLANES):raise ValueError('Unknown plane')
        started=time.perf_counter()
        with self.lock:
            # Freeze control values during a multisample readback.
            scene=json.loads(canonical(scene))
            pc,center=self._prepare(scene,None,False,None)
            base_block=np.frombuffer(self.light_block,'<f4').reshape(128,4)
            need_inv=np.any(base_block[68:112:6,0]>0) or base_block[7,0]>0 or np.any(base_block[8:56:6,3]>0)
            offsets=pattern(grid,base_block[0,3]>0)
            state=resolved(center,grid)
            if expected is not None and state!=expected:raise ValueError('Stale scene revision')
            self.basis=None
            vp=np.asarray(scene['vp'],dtype='d').reshape(4,4)
            draw_ms=0.
            for index,(dx,dy) in enumerate(offsets):
                if progress:progress(index/len(offsets))
                if grid>1:
                    mat=vp.copy()
                    mat[0]+=2*dx*vp[3]/self.w
                    mat[1]+=2*dy*vp[3]/self.h
                    pc=mat.T.astype('<f4').tobytes()+pc[64:]
                    if need_inv:
                        sample_block=base_block.copy()
                        sample_block[1:5]=np.linalg.inv(mat).T
                        self._bind(sample_block.tobytes())
                self.revision+=1
                op=2 if index else 1
                reply=self._send(struct.pack('<cII',b'A',self.revision,op),pc).split()
                if len(reply)!=3 or reply[:2]!=['A',str(self.revision)]:raise RuntimeError('Film sample failed')
                draw_ms+=float(reply[2])
            ready=time.perf_counter()
            pixels=self.w*self.h
            cap=pixels//4
            result={}
            for name in planes:
                i=stage.PLANES.index(name)
                buf=np.empty((pixels,4),'<f4')
                for first in range(0,pixels,cap):
                    n=min(cap,pixels-first)
                    if self._send(struct.pack('<cIII',b'D',i,first,n))!=f'D {i} {first} {n}':
                        raise RuntimeError('Bad film readback')
                    buf[first:first+n]=np.ndarray((n,4),'<f4',buffer=self.mem)
                buf*=1./len(offsets)
                if not np.isfinite(buf).all():raise ValueError('Non-finite film values')
                result[name]=buf.reshape(self.h,self.w,4)
            stop=time.perf_counter()
            return result,dict(state=state,center=center,geometry=self.geometry,frame=scene['frame'],shader=self.shader,
                camera=scene['camera'],samples=len(offsets),sequence=self.revision,worker_ms=draw_ms,
                read_ms=(stop-ready)*1000,total_ms=(stop-started)*1000,device=self.device)
    def close(self):
        if self.proc:
            with contextlib.suppress(OSError):
                if self.proc.poll() is None:
                    self.proc.stdin.write(b'Q')
                    self.proc.stdin.flush()
            try:self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdin.close()
            self.proc.stdout.close()
            self.proc=None
        self.mem.close()
    def __enter__(self):return self
    def __exit__(self,*exc):self.close()
