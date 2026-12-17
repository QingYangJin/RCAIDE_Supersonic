"""Separate workstation replay of unmodified g2.3.0 with official local dependencies."""
import argparse
import hashlib
from pathlib import Path
from backend import G2,load
from collect import write


def sha(path):
    return hashlib.sha256(Path(path).read_bytes().replace(b'\r\n',b'\n')).hexdigest()


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--folder',type=Path,default=Path('runs/official'))
    p.add_argument('--src',type=Path)
    p.add_argument('--airfoils',type=Path)
    p.add_argument('--execute',action='store_true')
    a=p.parse_args()
    g=load(G2)
    if a.src:
        g.SRC=str(a.src.resolve())
    if a.airfoils:
        g.AFDIR=str(a.airfoils.resolve())
    print(g.MODEL_VERSION,g.SRC,g.AFDIR,sha(G2))
    if not a.execute:
        raise SystemExit()
    if g.MODEL_VERSION!='g2.3.0' or sha(G2)!='5f524e01f24907a2d93c55e4f4a8ddfd73d7a8fb04c0db329e453faa06f00fbd':
        raise ValueError('Check g2 against #26')
    source=sha(g.SRC)
    for k,f in g.AF_FILES.items():
        data=Path(g.AFDIR,f).read_bytes().replace(b'\r\n',b'\n').replace(b'\n',b'\r\n')
        if hashlib.sha256(data).hexdigest()!=g.AF_SHA[k]:
            raise ValueError('Airfoil mismatch '+f)
    a.folder.mkdir(parents=True,exist_ok=False)
    g.LEDGER=str(a.folder/'official.jsonl')
    g.CACHE=str(a.folder/'cache.jsonl')
    g.AFOUT=str(a.folder/'airfoils')
    r=g.evaluate_aircraft(g.X0,g.TASK_MATRIX['T01'],use_cache=False)
    success=bool(r.get('feasible') and g.vlm_call_count()==30 and
                 len(r['summary']['segments'])==7 and
                 abs(r['objective_fuel_kg']-4161.444669708770)<1.e-5)
    write(a.folder/'replay.json',dict(passed=success,vlm_calls=g.vlm_call_count(),
                                     g2_sha=sha(G2),source_sha=source,record=r))
    print('PASS' if success else 'FAIL',r.get('failure_codes'),r.get('objective_fuel_kg'))
    raise SystemExit(0 if success else 1)
