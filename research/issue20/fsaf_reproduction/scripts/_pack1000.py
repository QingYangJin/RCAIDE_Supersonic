# -*- coding: utf-8 -*-
"""把 1000 轮档的 46 个结果 JSON 打包（原始结果体积大，逐文件推送成本高）。"""
import glob, os, zipfile
HERE = os.path.dirname(os.path.abspath(__file__))
fs = sorted(glob.glob(os.path.join(HERE, 'out', 'a3res', 'a3b1000_*.json')))
out = os.path.join(HERE, 'out', 'a3res_1000.tar.gz')
import tarfile
with tarfile.open(out, 'w:gz') as tf:
    for f in fs:
        tf.add(f, arcname=os.path.join('a3res', os.path.basename(f)))
print('packed', len(fs), 'files ->', out, os.path.getsize(out), 'bytes')