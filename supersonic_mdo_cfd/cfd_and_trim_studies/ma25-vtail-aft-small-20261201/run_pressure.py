import argparse
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT.parent/'ma25-fixed-tail-20261201'))
import pressure_check

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('geometry')
    parser.add_argument('angles',type=float,nargs='+')
    args=parser.parse_args()
    pressure_check.HERE=ROOT
    print(pressure_check.run(ROOT/args.geometry,3.5,args.angles),flush=True)
