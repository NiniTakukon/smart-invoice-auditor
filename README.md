# 数电发票智能审核、查重与 A4 拼版归档工具

**smart-invoice-auditor** 是面向财务人员与报销审核场景的中文离线浏览器工作台。采用 **FastAPI + 零构建纯本地静态前端**（`0px` 纯直角财务 ERP 工作台风格，无任何外网 CDN 依赖）：把一个批次的电子发票拖进来，即可完成抬头/税号精确核验、金额勾稽、本批与 SQLite 历史查重、常驻右侧分屏原件对照与行内纠错，确认后一键导出 Excel 台账、按规则重命名的 ZIP 归档包以及 A4 拼版打印稿。只有主动点击入库才会写入报销历史。

![审核界面，展示九张虚构发票](docs/demo.png)

## 选择运行方式

| 用途 | 已激活虚拟环境时的命令 | 数据来源 |
| --- | --- | --- |
| 公开演示 | `uvicorn app:app --host 127.0.0.1 --port 7860` | 自动载入 9 张仿真票据，每个浏览器会话独立建库 |
| 本机自用 | `python local_app.py` | 本机批量导入、离线中文 OCR 与正式 SQLite 台账 |

公开入口（`app.py`）始终只使用内置样例，服务端强制关闭上传、字段编辑、历史删除与视觉接口，任何网址参数、Cookie 或表单都无法切换到正式台账。本机入口（`local_app.py`）仅绑定回环地址 `127.0.0.1`，且仅在未设置 `INVOICE_DEMO_ONLY` 或其值为 `0` 时允许处理真实发票。请勿把本机入口部署到服务器或通过隧道对外开放。

## 安装与启动

本机 OCR 版使用 Python 3.10 至 3.12，推荐 3.12。基础版和公开演示支持 Python 3.10 及以上。进入本仓库根目录，在 Windows PowerShell 中运行以下命令：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-local.txt
.\.venv\Scripts\python.exe local_app.py
```

macOS 或 Linux 可运行以下命令：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-local.txt
python local_app.py
```

启动后会自动打开 [本地工作台](http://127.0.0.1:8501)（如果 8501 被占用会自动顺延端口，也可传 `--port` 或 `--no-browser`）。首次启动本机自用模式会自动建立空的正式台账，无需 API 密钥，也无需提前运行样例脚本。

Windows 安装依赖后，可直接双击根目录的 `启动本机审核.cmd`。仅部署仿真演示站时安装 `requirements.txt` 即可，无需安装 OCR 模型。

## 三分钟演示

1. 进入演示版（或在本机版点顶栏「加载演示数据」），首屏为全宽双栏 **我的工作台**，直接汇总当前批次的可报销金额、异常清单、生效口径与最近入库记录。
2. 在默认规则下，应看到 **9 张，原始票面总额 ¥5,748.40，3 张通过，3 张需复核，3 张驳回**；**审核通过可报销金额为 ¥971.00**（原始总额含重复项，不直接作为应报销金额）。
3. 进入 **批量智能审核**，明细按开票日降序分组并展示日小计，通过项低噪灰显、仅「驳回」与「需复核」显色。右侧常驻 420px 原件对照区，点击任意行或按键盘 `↑ / ↓` 连续审票时左侧表格零挤压抖动，点击 PDF/图片票面可放大查看高清大图。
4. 在 **企业与审核规则** 中把单笔上限调到 500 元并保存，观察第 1 张票自动进入需复核状态；点顶栏「重置演示」恢复默认规则与临时库。
5. 切换 **A4 拼版打印**。5 张 PDF 双拼生成 3 页，四拼生成 2 页。预览直接渲染实际下载的 PDF，打印请选择 A4、实际大小。
6. 点击「写入历史库」将通过的 3 张写入独立临时台账，台账从 1 条增至 4 条；重新加载演示后，原先通过的 3 张会立即命中历史重复。演示入库与重置均不会影响正式台账。

| 样例 | 格式 | 默认结果 | 检查重点 |
| --- | --- | --- | --- |
| 01 技术服务、02 办公耗材、03 市内交通 | PDF、XML、OFD | 通过 | 三个销方，仿真税率 6%、13%、9% |
| 04 重复提交 | PDF | 驳回 | 与 01 同号，保留首次提交 |
| 05 抬头有误 | XML | 驳回 | 购方少字及税号末位错误 |
| 06 上年住宿 | PDF | 需复核 | 跨年且超期 |
| 07 连号采购、08 连号超额 | PDF、OFD | 需复核 | 两张同销方连号，08 还命中敏感词与单笔限额 |
| 09 已报销 | PDF | 驳回 | 命中预置历史，展示首次入库日期、文件和批次 |

## 本机自用流程

- **设置企业信息**：进入左侧「企业与规则」，把示例公司名称和税号改为自己的标准值。抬头与税号精确比对，空格、大小写和全半角括号都会触发校验差异提示。
- **批量导入**：在工作台右栏或审核页「+ 导入发票」拖拽或选择 PDF、XML、OFD、PNG、JPG、JPEG、BMP、WebP。上限为单份 20 MB、单批 100 份且总计 100 MB。一个文件对应一张票，单份 PDF 限 40 页。
- **自动识别**：XML、OFD 和文本 PDF 优先读取原生字段；图片和无文字层 PDF 默认由本机 RapidOCR 在 CPU 上离线识别。无法识别的字段可人工补录。
- **常驻分屏核对与行内修正**：在「批量智能审核」点击任意发票行或按 `↑ / ↓`，右侧直接展示 PDF/图片原件（支持点图放大）或 XML/OFD 结构化票面与提取文本片段。点右侧「编辑字段」可边看上方原件边修改下方字段，OCR/多页结果可勾选「已对照原件核对」并保存重审。
- **导出与入库**：支持一键导出 Excel 汇总台账、按规则重命名的 ZIP 归档包（可选仅通过或全批次）和 A4 拼版 PDF。通过项采用 SQLite 唯一键加事务写入历史库，入库后锁定当次审核快照以便归档导出。历史查重页支持检索、导出与二次确认删除。

### 审核规则

| 状态 | 触发条件 |
| --- | --- |
| REJECT 驳回 | 与历史记录同号、本批后续重复、购方名称或税号与配置不一致、票号格式异常、关键字段缺失、价税差额大于 0.02 元 |
| WARN 需复核 | 跨自然年、超过默认 90 天、未来日期、同一销方相邻票号、单笔超过默认 2000 元、商品摘要命中敏感词、视觉识别或多页待确认 |
| PASS 通过 | 无驳回和预警项 |

驳回优先，同时保留同一张票的全部告警原因。所有金额计算使用 `decimal.Decimal`，勾稽容差含边界：`abs(不含税金额 + 税额 - 价税合计) <= Decimal("0.02")`。

本工具执行企业内部报销审核规则，不提供税务机关联网验真、签章验证或抵扣资格判定。

### 导出内容

| 文件 | 范围与用途 |
| --- | --- |
| `报销审核汇总台账.xlsx` | 全批次审核结果明细、仅 WARN 与 REJECT 的异常告警清单、按销方统计汇总。三表合计均在导出时计算，票号按文本保存。 |
| `发票归档包.zip` | 可选仅通过或全部，按 `YYYYMMDD_金额_销方简称_发票号.ext` 改名，保留原始文件字节。 |
| `A4拼版打印.pdf` | 全批次 PDF 原页及图片按原比例双拼或四拼，带浅灰裁切虚线。 |
| `历史查重台账.xlsx` | 当前历史检索结果及价税合计。 |

## 技术架构

```mermaid
flowchart LR
  A[纯本地 0px 静态前端 web/] <-->|JSON / PNG / 文件流| B[FastAPI 服务端 app.py / local_app.py]
  B --> C{文件类型}
  C -->|XML 或 OFD| D[安全 XML 解析与 ZIP 元数据]
  C -->|PDF| E[PyMuPDF 与 pdfplumber]
  C -->|图片 / 扫描 PDF| F{授权使用视觉接口}
  F -->|否| G[本机离线 RapidOCR]
  F -->|是| H[严格 JSON 视觉接口]
  D & E & G & H --> I[InvoiceRecord]
  I --> J[确定性审核与 Decimal 勾稽]
  K[(SQLite 历史台账)] <--> J
  J --> L[Excel 台账 · ZIP 归档 · A4 拼版]
```

前端完全零构建、零外部 CDN（`web/index.html`、`web/styles.css`、`web/app.js`），状态变更接口均带同源安全头校验与 `Cache-Control: no-store`。

## 隐私与可选视觉识别

**本机默认完全离线**。`local_app.py` 仅监听 `127.0.0.1`，前端无任何外链资源。未开启视觉接口时，不会向外部发送任何财务数据。SQLite 文件位于 `data/invoice_ledger.db`，未做额外磁盘加密，请注意本机目录权限与定期备份。

如需在本机对模糊扫描件/照片启用视觉大模型识别，可在启动前配置环境变量，并在「企业与规则」页显式勾选授权：

```powershell
$env:LLM_API_KEY = "<由你保管的密钥>"
$env:LLM_BASE_URL = "https://your-provider.example/v1"
$env:LLM_MODEL = "<支持图像输入和 JSON 输出的模型>"
.\.venv\Scripts\python.exe local_app.py
```

## 部署公开演示站（多种免费 / Docker 托管方式）

仓库已移除 Streamlit 依赖，提供标准 FastAPI 容器与蓝图配置，默认设置 `INVOICE_DEMO_ONLY=1`（强制只读仿真演示模式，每个浏览器会话自动隔离临时 SQLite）。推荐以下三种托管方式：

### 方式 1：Hugging Face Spaces（Docker 免费托管 · 推荐）

1. 登录 [Hugging Face Spaces](https://huggingface.co/spaces)，点击 **Create new Space**。
2. SDK 选择 **Docker（Blank）**，硬件选免费 **CPU basic**。
3. 将本仓库代码推送到该 Space（或在 Space 的 `README.md` 顶部 YAML 保留 `sdk: docker` 和 `app_port: 7860`）。
4. 仓库内置的 [Dockerfile](Dockerfile) 已默认监听 `7860` 端口、使用 UID `1000` 非 root 用户并锁定 `INVOICE_DEMO_ONLY=1`，构建完成后即可直接访问公开演示地址。

### 方式 2：Render（连接 GitHub 一键自动部署）

仓库根目录已内置 [render.yaml](render.yaml) 蓝图：

1. 登录 [Render](https://render.com/)，点击 **New + → Blueprint**，选择你的 GitHub 仓库。
2. Render 会自动识别 `render.yaml`（Docker 运行时、免费 Plan、`INVOICE_DEMO_ONLY=1`、健康检查 `/api/health`），点击 **Apply** 即可上线，后续 `git push` 自动重新部署。

### 方式 3：本地 Docker / Railway / Fly.io / 自有服务器

```bash
docker build -t smart-invoice-auditor .
docker run --rm -p 127.0.0.1:7860:7860 smart-invoice-auditor
```

启动后访问 `http://127.0.0.1:7860`。部署到 Railway、Fly.io、Cloud Run 或自有服务器时，容器会自动读取平台注入的 `PORT` 环境变量（默认 `7860`）并保持公开演示隔离模式。

## 开发与测试

```bash
python -m pip check
python scripts/generate_samples.py
pytest -v
```

```text
smart-invoice-auditor/
├── app.py                         FastAPI 服务端与公开演示入口
├── local_app.py                   仅监听 127.0.0.1 的本机正式入口
├── web/
│   ├── index.html                 0px 纯直角财务 ERP 页面骨架
│   ├── styles.css                 零外链本地样式表（支持财务蓝 / 炭黑顶栏）
│   └── app.js                     离线前端交互、常驻分屏核对与键盘连审
├── src/
│   ├── models.py                  字段、日期和 Decimal 金额类型
│   ├── parser.py / native.py      文本 PDF、XML、OFD 原生提取
│   ├── ocr.py / vision.py         离线中文 RapidOCR 与可选视觉接口
│   ├── db.py / auditor.py         SQLite 历史查重与确定性审核规则
│   └── exporter.py                Excel、ZIP、A4 拼版与图像渲染
├── scripts/generate_samples.py    演示样例生成与回读校验
├── tests/                         解析、审核、导出、OCR、API 隔离测试
├── Dockerfile                     标准容器部署（适配 HF Spaces / Render / Railway）
├── render.yaml                    Render 一键 Blueprint 部署配置
├── requirements.txt               轻量演示依赖（FastAPI + 解析导出）
├── requirements-local.txt         本机完整依赖（含 RapidOCR 与测试工具）
├── 启动本机审核.cmd                Windows 一键启动本机正式工作台
├── README.md
└── LICENSE
```

## 开源许可

本项目采用 [GNU AGPL v3.0](LICENSE)（AGPL-3.0-only）。发布或部署修改版前请阅读许可证，并保留相关依赖的许可声明。
