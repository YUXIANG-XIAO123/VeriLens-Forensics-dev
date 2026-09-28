# 数据清单（data/manifest）

本目录入库的是**数据清单与固定测试集定义**，不包含任何图像内容。

## 为什么只入库清单

四个数据集均为第三方学术数据集，其许可条款限制再分发：

| 数据集 | 许可要点 |
|---|---|
| STFD | 仅限学术研究；Readme 明确请求不要再分发其中图像 |
| AutoSplice | 仅限学术研究，教育机构可非商业使用 |
| GRIP / CMFD | 仅限信息与非营利目的，未授权其他用途 |
| Columbia | Readme 未附许可条款，仅要求引用 ICME 2006 论文 |

因此本仓库不提交 `data/` 下的任何图像。清单的作用是让任何人拿到仓库后，能按同一口径重建本地数据并逐项校验，从而让评测结果可复现、可对齐。

## 文件说明

| 文件 | 内容 |
|---|---|
| `sources.json` | 每个数据集的本地路径、来源地址、引用信息、许可要点、目录结构与文件计数 |
| `testset_stfd.json` | STFD 固定测试集定义：五类各 24 张共 120 张，含每张图像与掩膜的 SHA256 |

## 重建与校验

```bash
# 生成或刷新清单（扫描本地 data/ 目录）
python scripts/make_data_manifest.py

# 校验本地数据与已入库清单是否一致
python scripts/make_data_manifest.py --verify
```

本地数据需先按 `sources.json` 中的 `download_url` 自行获取，解压到各自的 `local_path`。

## 固定测试集的抽样口径

STFD 测试集按 `equidistant_by_sorted_filename` 抽样：对每个类别，把 `tamper/` 下的文件名升序排序，取等间隔的 24 个。该算法确定、与随机种子无关，任何人重跑都得到同一批样本。

样本以 SHA256 固定，而不是以文件拷贝的形式分发。这既满足许可要求，也保证比对时不会因为图像副本之间的细微差异产生分歧。

## 待决事项

`testset_stfd.json` 只记录 STFD 的五个原始类别名，未做枚举映射。STFD 的五类与产品契约的 `type_hint` 枚举（`splice` / `copy_move` / `recompress` / `inpaint` / `unknown`）并非一一对应，其中 Insertion 与 Replacement 没有独立落点。映射方案定稿后应回写本文件，并同步更新产品说明书 5.3 数据集表。
