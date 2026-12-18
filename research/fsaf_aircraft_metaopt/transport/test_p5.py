"""Checks of constrained rollout, causal features and sparse initialization."""
import copy,unittest
import numpy as np
import torch
from design import T,X,XB,values,read
from policy import Ensemble
from p5_train import pilot,state,one_task,rollout
from p5_probe import proposals


class Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        torch.manual_seed(42)
        torch.set_num_threads(1)
        cls.data,_=pilot()
        cls.net=Ensemble(8,16,features=5)
        cls.target=copy.deepcopy(cls.net).requires_grad_(False)

    def test_pinned(self):
        self.assertEqual([int(np.isfinite(v[2]).sum()) for v in self.data.values()],[7,7,6,4,8,1,0,6])

    def test_sparse(self):
        for key in ['S4_06','S4_07']:
            self.net.zero_grad()
            loss,info=one_task(self.net,self.target,self.data[key],12,5)
            self.assertEqual(info['unique'],6)
            if key=='S4_07':
                self.assertIsNone(info['best_kg'])
                self.assertIsNone(info['first_feasible'])
                self.assertGreater(info['min_violation'],0.)
            loss.backward()
            for w in self.net.parameters():
                self.assertTrue(torch.isfinite(w.grad).all())

    def test_no_future_labels(self):
        item=self.data['S4_05']
        t,x,y,v=item
        _,q,_,seq=rollout(self.net,self.target,item,34,5)
        y,v=y.copy(),v.copy()
        unseen=list(set(range(len(x)))-set(seq[:4]))
        y[unseen]=np.nan
        v[unseen]=.5
        _,q2,_,seq2=rollout(self.net,self.target,(t,x,y,v),34,5)
        np.testing.assert_array_equal(q[0][0],q2[0][0])
        self.assertEqual(seq[:5],seq2[:5])

    def test_full_size(self):
        x=np.array([list(values(r,X).values()) for r in read('wings') if r['use']=='fit'])
        item=(self.data['S4_07'][0],x,np.full(96,np.nan),np.linspace(.01,.8,96))
        _,q,_,seq=rollout(self.net,self.target,item,7,2)
        self.assertEqual((len(q),len(set(seq))),(16,64))
        self.assertTrue(np.isfinite(q[0][0]).all())

    def test_equivalence(self):
        b=Ensemble(0)
        x=torch.randn(1,40,4)
        t=torch.tensor([[self.data['S4_07'][0][k] for k in T]],dtype=x.dtype)
        for z in (0,8):
            net=Ensemble(z,features=5)
            net.expand(b.theta.detach())
            torch.testing.assert_close(net(torch.cat((x,torch.rand(1,40,1)),2),t),b(x,t),rtol=1e-5,atol=1e-6)

    def test_scope(self):
        rows=list(proposals())
        self.assertEqual(len({r['design_id'] for r in rows}),51)
        for r in rows:
            x=np.array(list(values(r,X).values()))
            self.assertTrue(np.all((XB[:,0]<=x)&(x<=XB[:,1])))
        for r in rows[:3]:
            src=next(w for w in read('wings') if w['design_id']=='X'+r['design_id'][1:])
            self.assertEqual([k for k in X if r[k]!=float(src[k])],['x15'])


if __name__=='__main__':
    unittest.main(verbosity=2)
