"""Numerical cross-checks against the aircraft adapter, with no external checkpoint."""
import copy,json,sys,unittest
import numpy as np
import torch
from torch.nn.utils import vector_to_parameters
from design import ROOT,T,X,values
from p4_train import Ensemble,td,direction,inner_loop,synthetic,train,encvec
from contracts import dataset_contract
from test_transport import scratch
sys.path.insert(0,str(ROOT.parent/'scripts'))
from fsaf_svgd import svgd_kernel
from fsaf_td import td_loss_v4
from fsaf_policy import MLP


def unpack(row,width):
    a,b=[MLP(n,1,[width]*4,torch.relu) for n in (4,2)]
    params=list(a.parameters())+list(b.parameters())
    vector_to_parameters(row.detach().clone(),params)
    return a,b,params


class Checks(unittest.TestCase):
    def setUp(self):
        torch.set_num_threads(1)
        torch.manual_seed(914)
        self.data=synthetic(1)
        self.t=next(iter(self.data.values()))[0]

    def test_reference(self):
        net=Ensemble(0)
        target=Ensemble(0).requires_grad_(False)
        rng=np.random.default_rng(17)
        batch=[dict(state=rng.normal(size=(6,4)).astype('f'),action=j%6,
                    reward=j/7-.2,next_state=rng.normal(size=(5,4)).astype('f'),
                    done=(j==7)) for j in range(8)]
        seq=[tuple(r.values()) for r in batch]
        theta=net.theta.detach().clone()
        errors=np.zeros(4)
        for _ in range(5):
            gradients=[]
            losses,expected=td(net,target,theta.detach(),seq,self.t)
            for i in range(5):
                a,b,params=unpack(theta[i],200)
                c,d,_=unpack(target.theta[i],200)
                loss,diag=td_loss_v4(a,b,c,d,batch)
                gradients.append(torch.cat([g.flatten() for g in torch.autograd.grad(loss,params)]))
                errors[0]=max(errors[0],float((expected[i]-torch.tensor(diag['expected_per_sample'])).abs().max()))
                errors[1]=max(errors[1],abs(loss.item()-losses[i].item()))
            weights=theta.detach().requires_grad_()
            grad,=torch.autograd.grad(td(net,target,weights,seq,self.t)[0].sum(),weights)
            ref=torch.stack(gradients)
            errors[2]=max(errors[2],float((grad-ref).abs().max()))
            k,r,_=svgd_kernel(theta,5)
            old=(k@ref-r)/len(params)
            errors[3]=max(errors[3],float((direction(theta,grad,len(params))-old).abs().max()))
            theta=theta-.01*old
        got=inner_loop(net,target,seq,self.t,5)
        print('Max abs error TD target, loss, gradient, direction, 5-step weights:',
              errors.tolist(),float((got-theta).abs().max()))
        self.assertLess(max(errors),2e-6)
        torch.testing.assert_close(got,theta,atol=2e-6,rtol=0)

    def test_restart(self):
        cfg=dict(model='tc',seed=84,inner=2)
        with scratch() as d:
            train(self.data,cfg,d/'a',2)
            net,tgt=train(self.data,cfg,d/'a',3)
            train(self.data,cfg,d/'b',3)
            states=[torch.load(d/k/'latest.pt',weights_only=True) for k in ('a','b')]
            for k in ['model','target','optimizer']:
                torch.testing.assert_close(states[0][k],states[1][k],atol=0,rtol=0)
            self.assertTrue((net.theta!=tgt.theta).any())
            self.assertTrue((encvec(net)!=encvec(tgt)).any())
            with self.assertRaises(ValueError):
                train(self.data,dict(cfg,inner=1),d/'a',4)

    def test_missing_corners(self):
        self.assertEqual(dataset_contract()['extreme_mch_alt_corners_missing'],
                         [[.50,16500.],[.85,8000.]])

    def test_synthetic_pool(self):
        self.assertEqual(len(self.data),8)
        self.assertTrue(all(k.startswith('S4_') and x.shape==(96,17)
                            and np.isfinite(y).any() for k,(t,x,y) in self.data.items()))

    def test_probe(self):
        from p4_probe import audit,plan,MODEL,metadata
        jobs=plan(8)
        self.assertEqual(len(jobs),72)
        with scratch() as d:
            (d/'run.json').write_text(json.dumps(metadata()))
            for i,row in enumerate(jobs):
                r=dict(model_version=MODEL,task=values(row,T),x=values(row,X),billable=True,
                       cache_hit=False,request_id=str(i),n_mission_calls=3,vlm_calls=90,
                       outcome='SOLVED',termination='CONVERGED',feasible=True,
                       objective_fuel_kg=float(i+1),failure_codes=[])
                (d/(row['job_id']+'.json')).write_text(json.dumps(dict(job=row,record=r)))
            result=audit(d,jobs)
            self.assertEqual(len(result['pairs']),28)
            self.assertTrue(all(v['common_feasible']==8 and v['rho'] is None for v in result['pairs']))
            (d/(jobs[-1]['job_id']+'.json')).unlink()
            self.assertFalse(audit(d,jobs)['pairs'])

    def test_delayed_target(self):
        net=Ensemble(8,12)
        target=copy.deepcopy(net).requires_grad_(False)
        rng=np.random.default_rng(17)
        transitions=[(rng.normal(size=(7,4)),2,.1,rng.normal(size=(4,4)),False)]
        with torch.no_grad():
            before=td(net,target,net.theta,transitions,self.t)[1]
            target.theta[:,-1].add_(2)
            after=td(net,target,net.theta,transitions,self.t)[1]
        torch.testing.assert_close(after-before,torch.full_like(after,1.96))


if __name__=='__main__':
    unittest.main(verbosity=2)
