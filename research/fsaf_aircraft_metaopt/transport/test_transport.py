"""Synthetic CPU tests only. Checkpoints live in temporary folders."""
import contextlib,shutil,unittest,os,tempfile,uuid,json
from pathlib import Path
import numpy as np
import torch
from design import *
from collect import metadata,MODEL
from meta import load_sources,episode
from policy import Ensemble,chaser


@contextlib.contextmanager
def scratch():
    """Temporary directory under the workspace. tempfile.mkdtemp ACLs can be
    unwritable for the launching account on sandboxed Windows, whereas a plain
    os.makedirs tree inherits the workspace ACL."""
    root=Path(__file__).resolve().parent/'_pytest_tmp'
    root.mkdir(exist_ok=True)
    path=root/('t'+uuid.uuid4().hex)
    path.mkdir()
    try:
        yield path
    finally:
        shutil.rmtree(path,ignore_errors=True)


def check_lhs(rows,keys,limits):
    x=np.array([[float(r[k]) for k in keys] for r in rows])
    u=(x-limits[:,0])/np.ptp(limits,axis=1)
    np.testing.assert_array_equal(np.sort((u*len(rows)).astype(int),axis=0),
                                  np.tile(np.arange(len(rows))[:,None],(1,len(keys))))


class DesignTests(unittest.TestCase):
    def test_lhs(self):
        verify()
        t=read('tasks')
        w=read('wings')
        check_lhs(t[:32],T,BOUNDS)
        check_lhs(w,X,XB)
        for i in range(0,48,8):
            check_lhs(t[i:i+8],T,BOUNDS)
        for i in range(0,128,32):
            check_lhs(w[i:i+32],X,XB)
        self.assertEqual(len(set(tuple(values(q,T).values()) for q in t)),130)
        check_lhs(t[56:120],T,ENVELOPE)
        for r in t[48:56]:
            z=np.array(list(values(r,T).values()))
            self.assertEqual(sum((z<BOUNDS[:,0])|(z>BOUNDS[:,1])),1)

    def test_pairs(self):
        t={r['task_id']:r for r in read('tasks') if r['split']=='source'}
        w={r['design_id']:r for r in read('wings')}
        jobs=read('source_jobs')
        self.assertEqual(len(jobs),4128)
        self.assertEqual(len(set(r['job_id'] for r in jobs)),4128)
        for r in jobs:
            self.assertEqual(values(r,T),values(t[r['task_id']],T))
            x=X0 if r['design_id']=='X000' else values(w[r['design_id']],X)
            self.assertEqual(values(r,X),x)
        self.assertEqual(sum(r['use']=='fit' for r in jobs),3072)

    def test_diagnostics(self):
        from diagnose import compare
        x=np.zeros((20,17))
        data={'A':({},x,np.arange(20.)), 'B':({},x,np.arange(20.)[::-1])}
        pair=next(compare(data))
        self.assertAlmostEqual(pair['rho'],-1.)
        self.assertEqual(pair['top10_overlap'],0.)

    def test_isolation(self):
        with scratch() as p:
            (p/'run.json').write_text(json.dumps(metadata()))
            for row in read('source_jobs'):
                if row['use']!='fit' or row['batch']!='1':
                    continue
                rec=dict(x=values(row,X),task=values(row,T),model_version=MODEL,outcome='SOLVED',
                         vlm_calls=30,n_mission_calls=1,cache_hit=False,billable=True,
                         history=[dict(mission_calls=1,vlm_calls=30,burn_kg=100.,segment_converged=[True]*7)],
                         objective_fuel_kg=100.,feasible=True,failure_codes=[])
                (p/(row['job_id']+'.json')).write_text(json.dumps(dict(job=row,record=rec)))
            g,h=load_sources(p,1)
            self.assertEqual(len(g),8)
            (p/'S4_01_X097.json').write_text('intentionally unreadable holdout')
            self.assertEqual(load_sources(p,1)[1],h)
            with self.assertRaises(FileNotFoundError):
                load_sources(p,2)

    def test_closure(self):
        from sizing import decode,close_mass,seed_fuel,ANCHORS
        with self.assertRaises(ValueError):
            decode(np.ones(17)*1.01)
        for row in read('tasks'):
            t=values(row,T)
            d=close_mass(t,X0,seed_fuel(t,X0))
            self.assertAlmostEqual(d['mass_residual_kg'],0.,places=6)
            self.assertAlmostEqual(d['area_m2']*X0['x1'],d['mass_kg'])
            self.assertAlmostEqual(d['static_N'],2*d['engine_N'])
        t=ANCHORS[0]
        def geom(x):
            return close_mass(t,x,6000.)
        base=geom(X0)
        for k,_,_,_,hi in VARS:
            self.assertNotEqual(base,geom(dict(X0,**{k:hi})))

    def test_billable(self):
        from unittest.mock import Mock,patch
        from evaluate import evaluate
        from sizing import ANCHORS
        g=Mock()
        g.vlm_call_count.return_value=30
        g.FROZEN={'stall_margin':1.3}
        def fake(g,t,d,rec):
            rec.update(mission_calls=1,burn_kg=4000.,capacity_kg=16000.,tank_ok=True,
                       throttle_max=1.01,throttle_min=.2,min_thrust_N=1.,stall_ratio=2.,stall_error=None)
        with patch('evaluate.solve',fake):
            r=evaluate(g,ANCHORS[0],X0)
            self.assertEqual((r['outcome'],r['n_mission_calls'],r['vlm_calls']),('SOLVED',2,60))
            self.assertIsNone(r['objective_fuel_kg'])
            self.assertIn('throttle_margin',r['failure_codes'])
            self.assertEqual(evaluate(g,ANCHORS[0],X0,1)['outcome'],'ERROR')


class PolicyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.manual_seed(37)
        torch.set_num_threads(1)
        cls.x=np.array([list(values(r,X).values()) for r in read('wings')[:96]])
        cls.y=cls.x[:,0]*3+cls.x[:,4]*12
        cls.task=values(read('tasks')[0],T)

    def test_resume(self):
        import meta
        from unittest.mock import patch
        tasks={r['task_id']:(values(r,T),self.x,self.y) for r in read('tasks')[:8]}
        def run(path,n):
            args=['meta.py','--model','tc','--scratch','--execute','--steps',str(n),
                  '--batches','1','--output',str(path)]
            with patch('sys.argv',args),patch('meta.load_sources',return_value=(tasks,'synthetic')):
                meta.main()
            return torch.load(path/'latest.pt',map_location='cpu',weights_only=True)
        with scratch() as d:
            a=d/'a'
            b=d/'b'
            run(a,1)
            resumed=run(a,2)
            direct=run(b,2)
            self.assertEqual(resumed['step'],2)
            torch.testing.assert_close(resumed['model'],direct['model'],rtol=0,atol=0)
            torch.testing.assert_close(resumed['optim'],direct['optim'],rtol=0,atol=0)

    def test_paired(self):
        net=Ensemble(8,16)
        y=self.y.copy()
        y[::3]=np.nan
        a=episode(net,self.task,self.x,y,42,adapted=False)
        b=episode(net,self.task,self.x,y,42,adapted=True)
        self.assertEqual(a[2][:48],b[2][:48])
        self.assertEqual(len(set(a[2])),64)
        self.assertTrue(np.isnan(y[a[2]]).any())
        self.assertEqual((a[3]['charged'],a[3]['billable'],a[3]['initial_observed']),(64,64,32))
        self.assertGreaterEqual(a[3]['infeasible_charged'],1)

    def test_gradient(self):
        for z in (0,8):
            net=Ensemble(latent=z)
            s,q,ids,_=episode(net,self.task,self.x,self.y,37)
            self.assertEqual((len(s),len(q),len(set(ids))),(16,16,64))
            for a,b in zip(s+q,(s+q)[1:]):
                np.testing.assert_array_equal(a[3],b[0])
            self.assertTrue(q[-1][4])
            loss=chaser(net,self.task,s,q)
            loss.backward()
            for p in net.parameters():
                self.assertTrue(torch.isfinite(p.grad).all())
                self.assertGreater(p.grad.norm().item(),0.)

    def test_causality(self):
        net=Ensemble(8,16)
        s,q,ids,_=episode(net,self.task,self.x,self.y,2)
        y=self.y.copy()
        y[ids[48:]]+=1000
        a,b,_,_=episode(net,self.task,self.x,y,2)
        for left,right in zip(s,a):
            np.testing.assert_array_equal(left[0],right[0])
            self.assertEqual(left[2],right[2])
        np.testing.assert_array_equal(q[0][0],b[0][0])
        self.assertEqual(q[0][1],b[0][1])

    def test_theta710_real_loading(self):
        import hashlib
        path=Path('D:/RCAIDE/research/fsaf_reproduction/checkpoints/iter_0710/theta_710')
        if not path.exists():
            self.skipTest('theta_710 not present on this machine')
        self.assertTrue(hashlib.sha256(path.read_bytes()).hexdigest().startswith('2179ae9337fefb6a'))
        raw=torch.load(path,map_location='cpu',weights_only=True)
        self.assertEqual(tuple(raw.shape),(5,243202))
        self.assertEqual(raw.dtype,torch.float32)
        m=Ensemble(latent=8)
        m.initialize_710(path)
        self.assertEqual(tuple(m.theta.shape),(5,246402))
        b=Ensemble(latent=0)
        b.expand(raw)
        torch.testing.assert_close(b.theta,raw,rtol=0,atol=0)
        states=torch.randn(2,30,4); tasks=torch.tensor([list(self.task.values())]*2,dtype=torch.float32)
        q=b(states,tasks); qt=m(states,tasks)
        torch.testing.assert_close(q,qt,rtol=0,atol=0)
        self.assertTrue(torch.isfinite(q).all())
        with self.assertRaises(ValueError):
            m.initialize_710(Path('D:/RCAIDE/research/fsaf_aircraft_metaopt/transport/design.py'))
        # out-of-domain (extrapolated) task stays finite: no clipping
        far=torch.tensor([[0.50,350.,7000.,8000.],[0.85,6500.,55000.,16500.]],dtype=torch.float32)
        qf=m(states[:2],far)
        self.assertTrue(torch.isfinite(qf).all())
        self.assertGreater(float((qf[0]-qf[1]).abs().max()),0.)

    def test_action_consistency_and_perturbation(self):
        from policy import adapt
        net=Ensemble(8,16)
        s,q,ids,_=episode(net,self.task,self.x,self.y,11,adapted=True)
        # query support/query are disjoint, fixed order slice at 48 and paired seeds
        self.assertEqual(len(s),16); self.assertEqual(len(q),16)
        self.assertEqual(len(set(ids)),64); self.assertEqual(len(s+q),32)
        # scores deterministic for same state/task and move continuously with task
        sc1=net.scores(s[0][0],self.task); sc2=net.scores(s[0][0],self.task)
        np.testing.assert_array_equal(sc1,sc2)
        tweak=dict(self.task); tweak['cruise_mach']=tweak['cruise_mach']+0.01
        sc3=net.scores(s[0][0],tweak)
        self.assertEqual(sc1.shape,(len(self.x)-32,))
        self.assertTrue(np.isfinite(sc3).all())
        self.assertGreater(float(np.abs(sc3-sc1).max()),0.)
        # adapt changes parameters in place? it returns new theta; model.theta must stay detached from graph
        th=adapt(net,net.theta,s[:4],self.task,track=True)
        self.assertNotEqual(float((th-net.theta.detach()).abs().max()),0.)
        self.assertTrue(torch.isfinite(th).all())

    def test_warm_start_and_task_effect(self):
        b=Ensemble(0)
        self.assertEqual(list(b.theta.shape),[5,243202])
        s=torch.randn(2,500,4)
        s[1]=s[0]
        tasks=torch.tensor(BOUNDS.T,dtype=torch.float32)
        c=Ensemble(8)
        diff=c(s,tasks).mean(0).diff(dim=0)
        self.assertGreater(diff.std().item(),1e-7)
        c.expand(b.theta.detach())
        torch.testing.assert_close(c(s,tasks),b(s,tasks),rtol=1e-5,atol=1e-6)


if __name__=='__main__':
    unittest.main(verbosity=2)
