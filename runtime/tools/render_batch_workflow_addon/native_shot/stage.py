# SPDX-License-Identifier: GPL-3.0-or-later
"""Two independently compositable stage groups. Directions point towards the light."""
from functools import lru_cache
import copy
import math
import numpy as np

PLANES=('Combined','Beauty','Line','BeautyLineInteraction','Key','Rim','KeyLine','RimLine')
PARTS=('stage','skin','eye','hair','cloth','metal','emission','ink','trim','prop','back_hair','nose','neck','eye_shadow','lashes','brow','mouth')
HAIR=['hair','back_hair']
PROTECT=['eye','brow','lashes','eye_shadow']
ART=['skin','eye','nose','mouth','brow','lashes','ink','eye_shadow','emission']

def lamp(group,color,direction,power,gains,position=None,angle=38.,softness=.52):
    return dict(group=group,color=color,direction=direction,power=power,gains=gains,
        diffuse=list(HAIR),glint=list(HAIR),rim=list(HAIR),position=position,angle=angle,softness=softness)

def preset(name='duet'):
    # Unit-distance calibration. spot direction is the Blender local +Z axis.
    a=lamp('Key',[.055,.58,1.],[-.94,.19,.39],1.85,[.145,.24,1.16])
    b=lamp('Rim',[1.,.133,.045],[.96,-.33,.47],2.0,[.135,.18,1.05])
    look=dict(tint=[.54,.47,.68],tint_parts=list(HAIR),protect=list(PROTECT),lights=[a,b])
    if name=='base':return dict(tint=[1.,1.,1.],tint_parts=[],protect=list(PROTECT),lights=[])
    if name=='spot':
        # Point the cone at the hairline. Constant scene geometry, analytic 3D falloff.
        a.update(position=[-.36,-.24,1.83],direction=[-.31,-.19,.20],angle=24.,power=.24,
                 gains=[.66,.16,.55],color=[.12,.6,1.])
        b.update(color=[1.,.21,.07],power=1.7)
    elif name=='violet':
        a.update(color=[.36,.15,1.],power=2.7)
        b.update(color=[.04,1.,.84],power=1.95)
    elif name=='key':b['power']=0.
    elif name=='rim':a['power']=0.
    elif name=='unlit':a['power']=b['power']=0.
    elif name=='unlocked':
        for light in (a,b):
            light['diffuse']+=ART
            light['glint']+=['eye','skin']
            light['gains'][0]=.38
        look['protect']=[]
    elif name!='duet':raise ValueError(name)
    return look

KIT=['cloth','metal','trim','prop']
def costume(look):
    lights=look['lights']
    for i,light in enumerate(lights):
        for key in ('diffuse','glint','rim'):light[key]+=KIT
        if light['position'] is None:
            light['direction']=([-.53,-.86,.50] if not i else [.9,-.45,.23])
        elif i==0:
            light.update(position=[-.34,-.56,1.68],direction=[-.32,-.5,.30],angle=38.,
                         gains=[.33,.22,.95],power=.56)
    return look

def default_rule():
    return dict(casters=['prop','hair','back_hair','skin','metal','trim'],
                receivers=['cloth','metal','trim','prop'],strength=.94,bias=.00065,radius=1.4)

def mask(names):
    if not isinstance(names,list):raise ValueError('Expected region list')
    return _mask(tuple(names))

@lru_cache(maxsize=256)
def _mask(names):
    if len(set(names))!=len(names) or any(p not in PARTS for p in names):
        raise ValueError('Unknown or duplicate region')
    return sum(1<<PARTS.index(k) for k in names)

def vec(values,limit,low=0):
    if not isinstance(values,(tuple,list)) or len(values)!=3:raise ValueError('Expected RGB or XYZ')
    if not all(type(v) in (int,float) and low<=v<=limit for v in values):raise ValueError('Invalid vector')
    return values

MODES=('off','screen','space','debug')
SHADOW=dict(mode='space',lines=True,strength=.74,bias=.0005,radius=3.,casters=['hair'])

def bounds(a):
    # Project the world bounds, never the view-frustum bounds. The fixed light grid
    # must not slide over a static receiver with camera motion or subpixel jitter.
    lo=np.array([a[:,k].min() for k in range(3)],dtype='d')
    hi=np.array([a[:,k].max() for k in range(3)],dtype='d')
    return (lo+hi)*.5,max(.01,float(np.linalg.norm(hi-lo))*.525)

def projection(key,box):
    return _parallel(tuple(key),tuple(box[0]),box[1])

@lru_cache(maxsize=96)
def _parallel(key,center,radius):
    d=np.asarray(key,'d')
    d=d/np.linalg.norm(d)
    x=np.cross([0.,0.,1.] if abs(d[2])<.999 else [0.,1.,0.],d)
    x/=np.linalg.norm(x)
    y=np.cross(d,x)
    mat=np.eye(4)
    mat[:3,:3]=np.array([x,y,-.5*d])/radius
    mat[:3,3]=-mat[:3,:3]@center
    mat[2,3]+=.5
    mat.flags.writeable=False
    return mat

def bank(lights):
    """Four independently aimed sources per group. The two originals remain the anchors."""
    if len(lights)!=2:raise ValueError('Two anchors required')
    result=[]
    for idx,source in enumerate(lights):
        pivot=copy.deepcopy(source)
        pivot['power']*=.63
        result.append(pivot)
        side=1 if idx else -1
        for j,(dx,dy,dz) in enumerate(((.46,-.87,.24),(.23,.36,.81),(.91,-.24,-.18))):
            extra=lamp(source['group'],list(source['color']),[side*dx,dy,dz],
                       source['power']*(.12,.26,.13)[j],list(source['gains']))
            for k in ('diffuse','glint','rim'):extra[k]=list(source[k])
            result.append(extra)
    return result

def cone(d,pos,angle,box):
    # Perspective in Vulkan clip space. The optical axis points down local -Z.
    right=np.cross([0.,0.,1.] if abs(d[2])<.999 else [0.,1.,0.],d)
    right/=np.linalg.norm(right)
    near=.005
    far=max(.02,np.linalg.norm(box[0]-pos)+box[1]+near)
    m=np.zeros((4,4))
    m[:2,:3]=np.asarray([right,np.cross(d,right)])/math.tan(angle)
    m[3,:3]=-d
    m[2,:3]=-d*(far/(far-near))
    m[:,3]=-m[:,:3]@pos
    m[2,3]-=near*far/(far-near)
    return m

def pack(sc,box=None,lighting=None):
    x=sc.get('stage')
    if x is None:x=preset('base')
    if set(x)!={'lights','protect','tint','tint_parts'}:raise ValueError('Invalid stage settings')
    lights=x['lights']
    if not isinstance(lights,list) or len(lights)>8:raise ValueError('Up to eight stage lights supported')
    casts=sc.get('cast',dict(enabled=False,rules=[],debug=-1))
    if (not isinstance(casts,dict) or set(casts)!={'enabled','rules','debug'} or
            type(casts['enabled'])!=bool or type(casts['debug'])!=int or not isinstance(casts['rules'],list)):
        raise ValueError('Invalid light shadow rig')
    enabled=casts['enabled']
    rules=casts['rules']
    if len(rules)!=len(lights) and (enabled or rules):raise ValueError('Need one rule per stage light')
    if not -1<=casts['debug']<len(lights):raise ValueError('Invalid shadow preview index')
    buf=np.zeros((128,4),'<f4')
    buf[0]=[len(lights),mask(x['protect']),mask(x['tint_parts']),0]
    buf[5,:3]=vec(x['tint'],4.)
    # Face texels reserve the normal slots for designed SDF fields. The discrete
    # planar face direction follows the head rather than a texture gradient.
    head=np.asarray(sc['world_to_head'],dtype='d')
    if head.shape!=(3,3) or not np.isfinite(head).all() or np.linalg.norm(head[1])<1e-6:
        raise ValueError('Invalid head basis')
    buf[6,:3]=-head[1]/np.linalg.norm(head[1])
    options=sc.get('shadow',{})
    if not isinstance(options,dict) or set(options)-set(SHADOW):raise ValueError('Unknown shadow controls')
    sh=dict(SHADOW,**options)
    if type(sh['lines'])!=bool:raise ValueError('Expected line mode switch')
    gains=sc.get('group_gain',[1.,1.])
    if not isinstance(gains,list) or len(gains)!=2 or not all(type(g) in (int,float) and 0<=g<=8 for g in gains):
        raise ValueError('Invalid stage group gain')
    buf[60,:2]=gains
    buf[0,3]=int(sh['lines'])
    mode=MODES.index(sh['mode'])
    cast=mask(sh['casters'])
    if cast&3:raise ValueError('Background and skin cannot cast face shadows')
    if not (0<=sh['strength']<=1 and 0<=sh['radius']<=12 and 0<=sh['bias']<=.01):
        raise ValueError('Invalid shadow settings')
    buf[6,3]=mode
    buf[7,3]=sh['strength']
    if mode>=2 and cast:
        if box is None:raise ValueError('Shadow projection requires geometry')
        light=lighting if lighting is not None else sc['lights']
        buf[56:60]=projection(light['key'],box).T
        buf[7]=[cast,sh['bias']/(2*box[1]),sh['radius'],sh['strength']]
    buf[112,0]=casts["debug"]+1 if enabled else 0
    if enabled or buf[7,0] or any(l.get('position') is not None for l in lights):
        inv=np.linalg.inv(np.asarray(sc['vp'],'d').reshape(4,4))
        if not np.isfinite(inv).all() or abs(inv[3,2])<1e-8:raise ValueError('Use a perspective view for shadow or spot')
        buf[1:5]=inv.T
    # For perspective cameras, reciprocal clip w and pixel coordinates determine world position.
    for i,light in enumerate(lights):
        if set(light)!={'group','color','direction','power','gains','diffuse','glint','rim','position','angle','softness'}:
            raise ValueError('Invalid light settings')
        k=8+i*6
        d=np.asarray(vec(light['direction'],1e3,-1e3),'d')
        if np.linalg.norm(d)<1e-6:raise ValueError('Zero light direction')
        pos=light['position']
        if pos is not None:
            buf[k]=[*vec(pos,1e4,-1e4),1.]
        angle=light['angle']*math.pi/360
        blend=light['softness']
        if not (0.<angle<math.pi*.5 and 0.<=blend<=1. and 0.<=light['power']<=128.):raise ValueError('Invalid beam')
        buf[k+1]=[*list(d/np.linalg.norm(d)),math.cos(angle)]
        buf[k+2]=[*vec(light['color'],8.),light['power']]
        buf[k+3]=[mask(light[name]) for name in ('diffuse','glint','rim')]+[('Key','Rim').index(light['group'])]
        buf[k+4]=[*vec(light['gains'],8.),math.cos(angle*(1-blend))]
        if rules:
            rule=rules[i]
            if not isinstance(rule,dict) or set(rule)!={'casters','receivers','strength','bias','radius'}:
                raise ValueError('Invalid projection rule')
            src,dst=mask(rule['casters']),mask(rule['receivers'])
            if src&1 or dst&1 or not all(type(rule[key]) in (int,float) and 0<=rule[key]<=cap
                            for key,cap in [('strength',1.),('bias',.01),('radius',12.)]):
                raise ValueError('Invalid projection controls')
            if enabled and src and dst:
                if box is None:raise ValueError('Shadows require scene bounds')
                j=64+i*6
                m=projection(d,box) if pos is None else cone(d/np.linalg.norm(d),pos,angle,box)
                buf[j:j+4]=m.T
                buf[j+4]=[src,dst,rule['strength'],rule['radius']]
                buf[j+5,0]=rule['bias']
    return buf.tobytes()

def adjust(sc,group,field,value):
    sc=copy.deepcopy(sc)
    found=False
    for lamp in sc['stage']['lights']:
        if lamp['group']==group:
            lamp[field]=value
            found=True
    if not found:raise ValueError(group)
    pack(dict(sc,shadow={'mode':'off'}), (np.zeros(3),1.))
    return sc

def composite(planes,key=1.,rim=1.,ink=1.):
    """Linear mix. Each light carries its own covariance with ink coverage."""
    if not (0<=key<=8 and 0<=rim<=8 and 0<=ink<=1):raise ValueError('Mix outside range')
    if not set(PLANES).issubset(planes):raise ValueError('Missing stage layer')
    b=planes['Beauty'].copy()
    x=planes['BeautyLineInteraction'].copy()
    for name,gain in [('Key',key),('Rim',rim)]:
        if gain!=1.:
            b[:,:,:3]+=(gain-1.)*planes[name][:,:,:3]
            x[:,:,:3]+=(gain-1.)*planes[name+'Line'][:,:,:3]
    return b+ink*(planes['Line']-x)

def display(linear):
    c=linear[:,:,:3].clip(0.,1.)
    return np.rint((np.where(c<=.0031308,c*12.92,1.055*np.power(c,1./2.4)-.055))*255.).clip(0,255).astype('u1')
