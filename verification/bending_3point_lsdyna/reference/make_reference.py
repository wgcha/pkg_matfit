"""답 곡선을 만드는 CalculiX 정적 해석(1/4 대칭). 사용: python make_reference.py r5 "D=2.1,nz=8,ny=4,f=.8" """
import sys, numpy as np, subprocess
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[3] / "src"))
from ap_pkg_matfit.domain.hardening import HardeningLaw
def make(name,elastic=False,W=5.,nz=10,ny=5,f=1.,D=3.0,k=1e6):
    T,L,S,R=1.5,18.,15.,2.
    xs=np.unique(np.round(np.r_[np.linspace(0,2.5,int(20*f)+1),np.linspace(2.5,13,int(20*f)+1),np.linspace(13,17,int(20*f)+1),np.linspace(17,18,3)],9))
    ys=np.linspace(0,W/2,ny+1); zs=np.linspace(0,T,nz+1)
    nx=len(xs)-1; N={};nodes=[];
    def nid(i,j,k): return 1+i+(nx+1)*(j+(ny+1)*k)
    for k_ in range(nz+1):
        for j in range(ny+1):
            for i in range(nx+1): nodes.append((nid(i,j,k_),xs[i],ys[j],zs[k_]))
    el=[];top=[];bot=[];e=0
    for k_ in range(nz):
        for j in range(ny):
            for i in range(nx):
                e+=1; a=[nid(i,j,k_),nid(i+1,j,k_),nid(i+1,j+1,k_),nid(i,j+1,k_)]; b=[n+(nx+1)*(ny+1) for n in a]
                el.append((e,*a,*b)); xm=(xs[i]+xs[i+1])/2
                if k_==nz-1 and xm<2.5: top.append(e)
                if k_==0 and xm>12.5: bot.append(e)
    nb=len(nodes); rn={'P':[],'S':[]}; rel={'P':[],'S':[]}
    def arc(tag,cx,cz,a0,a1,na):
        nonlocal e
        base=nodes[-1][0]
        th=np.linspace(a0,a1,na+1); yy=(-.5,W/2+.5)
        def q(i,j,r): return base+1+i+(na+1)*(j+2*r)
        for r,rad in enumerate((R,R-.4)):
            for j in range(2):
                for i,t in enumerate(th):
                    nodes.append((q(i,j,r),cx+rad*np.sin(t),yy[j],cz+rad*np.cos(t))); rn[tag].append(nodes[-1][0])
        for i in range(na):
            e+=1; a=[q(i,0,1),q(i+1,0,1),q(i+1,1,1),q(i,1,1)]; b=[n+0 for n in (q(i,0,0),q(i+1,0,0),q(i+1,1,0),q(i,1,0))]
            el2=(e,*a,*b) 
            P=np.array([nodes[n-1][1:] for n in el2[1:]]); J=np.linalg.det([P[1]-P[0],P[3]-P[0],P[4]-P[0]])
            if J<0: el2=(e,*b,*a); face='S1'
            else: face='S2'
            rel[tag].append((el2,face))
    arc('P',0,T+R,np.pi-1.1,np.pi+.1,240); arc('S',S,-R,-1.0,1.0,400)
    o=['*NODE,NSET=NALL']+['%d,%.9g,%.9g,%.9g'%n for n in nodes]
    o+=['*ELEMENT,TYPE=C3D8I,ELSET=BEAM']+[','.join(map(str,x)) for x in el]
    o+=['*ELEMENT,TYPE=C3D8,ELSET=ROLL']+[','.join(map(str,x)) for t in 'PS' for x,_ in rel[t]]
    def nset(n,ids): 
        r=['*NSET,NSET='+n]; ids=list(ids); return r+[','.join(map(str,ids[i:i+10]))+',' for i in range(0,len(ids),10)]
    o+=nset('SX',[n[0] for n in nodes[:nb] if n[1]==0])+nset('SY',[n[0] for n in nodes[:nb] if n[2]==0])+nset('NP',rn['P'])+nset('NS',rn['S'])
    for nm,x in(('TOP',[(i,'S2') for i in top]),('BOT',[(i,'S1') for i in bot]),('MP',[(x[0],f) for x,f in rel['P']]),('MS',[(x[0],f) for x,f in rel['S']])):
        o+=['*SURFACE,NAME=%s,TYPE=ELEMENT'%nm]+['%d,%s'%y for y in x]
    law=HardeningLaw('swift_hs',800.,.005,.18,300.,650.,8.,.7,.5)
    o+=['*MATERIAL,NAME=M','*ELASTIC','200000.,.3']
    if not elastic:
        ep=np.arange(200)**2/199**2; o+=['*PLASTIC']+['%.8g,%.8g'%(s,x) for x,s in zip(ep,law.stress(ep))]
    o+=['*MATERIAL,NAME=R','*ELASTIC','200000.,.3','*SOLID SECTION,ELSET=BEAM,MATERIAL=M','*SOLID SECTION,ELSET=ROLL,MATERIAL=R']
    o+=['*SURFACE INTERACTION,NAME=C','*SURFACE BEHAVIOR,PRESSURE-OVERCLOSURE=LINEAR','%g,1.,0.001'%k,
        '*CONTACT PAIR,INTERACTION=C,TYPE=SURFACE TO SURFACE','TOP,MP','*CONTACT PAIR,INTERACTION=C,TYPE=SURFACE TO SURFACE','BOT,MS']
    o+=['*BOUNDARY','SX,1,1','SY,2,2','NS,1,3','NP,1,2','*STEP,NLGEOM,INC=1000','*STATIC','.01,1.,1e-6,.012','*BOUNDARY','NP,3,3,%g'%-D,
        '*NODE PRINT,NSET=NP,TOTALS=ONLY','RF','*NODE PRINT,NSET=NS,TOTALS=ONLY','RF','*END STEP']
    open(name+'.inp','w').write('\n'.join(o)+'\n')
def run(name):
    subprocess.run(['ccx',name],stdout=open(name+'.log','w'),env={'OMP_NUM_THREADS':'2','PATH':'/usr/bin'})
    import re; t=open(name+'.dat').read()
    v=re.findall(r'set NP and time\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)',t); return np.array([[float(a),float(d)] for a,_,_,d in v])
if __name__=='__main__':
    n=sys.argv[1]; kw=eval('dict(%s)'%(sys.argv[2] if len(sys.argv)>2 else '')); D=kw.get('D',3.0)
    make(n,**kw); a=run(n); x=np.r_[0,a[:,0]*D]; f=np.r_[0,-4*a[:,1]]; np.savetxt(n+'.csv',np.c_[x,f],delimiter=',')
    print(n,len(x),x[-1]); print([(d,round(float(np.interp(d,x,f)),1)) for d in (.05,.1,.15,.2,.3,.5,1,1.5,2,2.5,3)])
