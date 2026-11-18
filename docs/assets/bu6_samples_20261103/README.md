# 样例鉴定文书（B-U6 · 2026-11-03）

三份 PDF 由 `app.services.analysis.run_analysis` + `app.services.report_generator.generate_report`
直接调用生成，未经 Web 上传，用于核对报告字段与排版。

| 文件 | 来源 | 分数 | 档位 | 可用性 |
|---|---|---|---|---|
| `样例_域内改图_70分.pdf` | `演示样本/case01_amount_篡改.jpg` | 70 | 高 | 可用 · 仅供辅助筛查 |
| `样例_原件_0分.pdf` | `演示样本/case01_amount_原件.jpg` | 0 | 低 | 可用 · 仅供辅助筛查 |
| `样例_降级分支_传统回退.pdf` | 同图，`kernel=ui_unet` 且深度权重不可用 → 回退传统 | 0 | 低 | 受限 · 需人工复核 · **降级** |

## 生成参数

```
kernel      ui_unet（显式指定，避开 auto 走 open_vmunet）
域识别      ui，置信度 0.97
环境        Python 3.10.22 / torch 2.7.0+cu126 / torchvision 0.22.0
权重        weights/ui_unet.pt

降级样例的差异：把 UI_UNET_WEIGHT_PATH 指向不存在的路径，
深度通道随之 failed，融合层走 traditional_fallback（deep_attempted=True），
2026-11-07 按 #226 重新生成，报告带标准「降级」提示。
```

## 覆盖的字段

- `判定通道` 与 `最终分取自` 并列（#204）：前两份是「深度融合 / 深度通道」，降级样例是「传统回退通道 / 传统通道」
- `技术依据（本次）`（#204）：basis 三条 + 域 / 内核 / JPEG 量化表摘要
- `结果解释状态`（#199）：正常
- `域识别`（#204）：ui（置信度 97.0%）
- `内核成熟度`：已验证
- 三、证据解读段（#198）：可用性 / 结论 / 下一步 / 不能推出 / 技术依据（#207 的卡片样式在网页端，PDF 为纯文本版）
- **降级提示**（#226）：`label=降级` + 标准 message（「深度通道不可用（超时或异常）…」）。触发条件是 `mode=traditional_fallback` 且 `deep_attempted=true`；用户显式选 `kernel=traditional` 走同一路径但不报降级

## 待补

- 真实 App 改图（`#158` 素材，预期 0 分）——演示第二幕「演诚实」用
- 文档域（`doc_unet`，experimental）样例：需 `doc_unet` 权重，当前训练环境没有

## 复现

在装有 torch 的环境里：

```python
import hashlib, os
os.environ["UI_UNET_WEIGHT_PATH"] = "weights/ui_unet.pt"
from app.services import domain_guess as dg
from app.services.analysis import run_analysis
from app.services.report_generator import generate_report

p = "samples/case01_amount_tampered.jpg"
g = dg.guess(p)
r = run_analysis(p, kernel="ui_unet", guess_domain=g.get("domain"),
                 guess_confidence=g.get("confidence"))
raw = open(p, "rb").read()
image = {"filename": os.path.basename(p), "sha256": hashlib.sha256(raw).hexdigest(), "size": len(raw)}
generate_report(r, image=image)
```
