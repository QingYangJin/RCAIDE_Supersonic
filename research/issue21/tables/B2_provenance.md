# 本轮代码 / 权重 / 数据指纹

生成时间 2026-12-11T11:31:27；上游 pinghsieh/FSAF@7aeae0fd9797bfb91c50c49ca895e760624b56ae。

本地仓库 HEAD `ec65e5a9a723bc52df8075a395fcaf9e0fd0fc2b`；交付分支 `research/airborne-mission-fsaf-benchmark` @ `51d1e5dcd2438e823beb801856caa463dd4d6271`。

## 权重（训练 run `fsaf_src/fsaf/log/FSAF-GP-v0/2026-12-05-15-09-43`）

| 文件 | 字节 | sha256 |
|---|---|---|
| `theta_4 (shota3_gp0_* 5-shot 适配末步)` | 4865577 | `0215fd1e0f0b2bb3450d5dbc2eb6c52cb95cf76e992cb4b3ce51f62c02a129af` |
| `weights_710` | 979623 | `29559a8077fde8d394cdd7a8cd68abf0a32f36366a8ab37e3ddee3531f81572b` |
| `weights_999` | 979623 | `4b07c85eb8ff5a6d73fdc1bc981b63a7d7491310608a17ef130c4e6d49bcc50a` |

## 代码指纹

| 文件 | 字节 | sha256 |
|---|---|---|
| `a3_adapt.py` | 8036 | `ef9076e7990128a5c7eeca354bd94cc067c291050e3526a9154976b5b362cc70` |
| `a3_eval_all.py` | 20482 | `9f12a297938bfb6cc31111cac42278610147806869f1dc88000d5a4c1acd5e59` |
| `b2_ledger.py` | 6585 | `ad87425f1e281889c2e18367091316e12a18b7de6e30057e85e206fb76e81769` |
| `fsaf_src/MetaBO_transfer.py` | 3673 | `3ca8c541a3404bbbc5b33bc72c2b27dc298202a36d452d144937bc4b2d718ee9` |
| `fsaf_src/evaluate_fsaf_blackbox.py` | 9428 | `7bd41d611dd251ed6cf73b0fd82afee29cc45149a22d66ab7efc33cfc0c813bc` |
| `fsaf_src/evaluate_fsaf_gps.py` | 10758 | `516c8b40c2ec41803556255e68f4202c0840a3255cefea41e0b31c90382f3cf0` |
| `fsaf_src/fsaf/RL/DQN.py` | 30160 | `0bd60a7fe8e74d3467e9d3bc28e91e62940db81fc83ae2ec953ae05ceaaf8bd1` |
| `fsaf_src/fsaf/RL/batchrecorder.py` | 19475 | `3b8bc536ef6f13d6bea3ade19bb95d612f0a1097fe4a6cda9e77a167f4cbbd21` |
| `fsaf_src/fsaf/environment/function_gym.py` | 28129 | `c2039a16e2f8e34cec42f1636ab6435eeb6366f3e165ce764879b011f35be702` |
| `mk_b2_receipt.py` | 8358 | `9ab76e2da390be47e93dc7618fc3d9bfa3886011d56863a24d66ea0b98b08b76` |
| `run_train_fsaf_parallel.py` | 17354 | `4357d628ccf99c82d789d92090710c943abddd3395bfe5bd105a046ababd81b3` |

## 结果计数

| 类别 | 结果数 |
|---|---|
| B1 原协议 | 104 |
| B2 扩展 horizon | 103 |
| B2 等总成本 | 37 |
