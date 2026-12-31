# 差生文具检测仪 · 网页版

> 工欲善其事，必先利其器。但你已经利器三个月了，什么时候开始干活？

把每月扣费的 AI、写了一半的笔记软件和抽屉里的第三把键盘登记在一起。**Pencilcase Audit** 会算出它们每用一次要花多少钱，哪些功能重复，以及停掉哪些订阅可以少付多少现金。

这个分支适合部署到云服务器。打开网页就能填报，无需注册、安装客户端或授予设备权限。需要自动检查本机安装和本地 Git 仓库时，请使用 [master 本地版](https://github.com/U317-AleX/all-gear-no-idea/tree/master)。

![体检中心，演示数据](docs/screenshots/01-overview.png)

[自助填报](docs/screenshots/02-intake.png) · [文具台账](docs/screenshots/03-ledger.png) · [省钱模拟](docs/screenshots/04-simulator.png) · [诊断报告](docs/screenshots/05-report.png) · [手机预览](docs/screenshots/mobile-intake.png)

## 用 Docker Compose 启动

在装有 Docker Engine 和 Compose v2 的机器上运行以下命令。首次构建需要联网下载 Python 基础镜像、依赖和中文字体。

```bash
git clone --branch web --single-branch https://github.com/U317-AleX/all-gear-no-idea.git
cd all-gear-no-idea
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8765/api/health
```

在运行 Docker 的机器上打开 **http://127.0.0.1:8765**。端口占用时可在项目根目录的 `.env` 写入 `WEB_PORT=8080`，重新执行启动命令。用 `docker compose logs -f web` 看日志，`docker compose down` 停止并移除容器。

### 发布到云端

- **云主机 + 反向代理**。Compose 将端口绑定在宿主机回环地址。让域名指向服务器，开放 80 和 443，在同一宿主机运行 Caddy。将下面的示例域名改成自己的域名，Caddy 可自动申请证书。
- **托管容器平台**。选择 `web` 分支，构建上下文为仓库根目录，使用根目录的 `Dockerfile`。容器监听 `0.0.0.0:8765`，也会读取平台注入的 `PORT`。健康检查路径为 `/api/health`。无需持久卷、外部数据库、Git 或 API 密钥。
- **容器内的代理**。将代理和应用放到同一个 Docker 网络，将上游设为 `web:8765`。页面使用根路径，请用独立域名或子域名部署。

```caddyfile
audit.example.com {
    reverse_proxy 127.0.0.1:8765
}
```

应用没有登录门槛。只供个人或团队使用时，请在网关开启访问控制。开放公网时建议对报告和导出接口限流，启用 HTTPS，关闭请求正文记录。镜像以非 root 用户运行，Compose 另启用只读根文件系统、移除 Linux capabilities，临时目录使用内存。

也可直接构建并运行单个容器。

```bash
docker build -t pencilcase-audit:web .
docker run --rm -p 127.0.0.1:8765:8765 pencilcase-audit:web
```

## 三分钟盘点

1. 打开「自助填报」，输入工具名、计费周期、币种、金额和每周使用次数。实际金额未知时可留空，吃灰则填 0 次。批量添加的 32 个预设带有参考值，记得在台账核对。
2. 打开「文具台账」补填配置和工作时间、功能标签、套餐组、续费日。工作必需品可降低评分惩罚，不可替代的用途可单独标记。同一个套餐的附属权益填写相同套餐组，避免重复计费。
3. 按需填写最近 7、30 或 90 天的 Git 提交总数、活跃天数和仓库数量。跳过时会重分配评分权重。网页不接收仓库路径，也不会扫描浏览器所在电脑或云主机。
4. 查看「诊断报告」，切换温柔、正常或地狱模式。去「省钱模拟」一键采纳建议，再试着改动降档后的月费。所有操作仅用于测算，真实支付账户不会受到影响。
5. 点击「保存体检快照」跟踪变化，或下载 PNG、SVG、独立 HTML。体检中心还可导出近期续费日历。想先看看效果，可以随时进入隔离的演示模式。

### 分享示例

下面是用演示档案生成的小票。[查看完整 PNG 长图](docs/screenshots/sample-full.png)。长图展示重点诊断，逐项处方请使用完整 HTML。

<img src="docs/screenshots/sample-receipt.png" width="380" alt="匿名分享小票，示例数据">

## 数据和隐私

**浏览器保存，服务器计算。** 每次打开、修改、模拟或导出时，浏览器会把台账、设置（含昵称）、活跃度及历史摘要以 JSON 发给当前站点。FastAPI 在请求中计算，不把台账写入服务器数据库或文件。网页在发出请求前移除私人备注。请只使用信任的部署实例，站点运营方和反向代理在技术上可以看到请求内容。

- 浏览器通过 `localStorage` 的 `pencilcase-audit.web.v1` 保存台账，最多 200 件工具、20 条历史快照。请求体上限为 2 MiB。演示数据只在页面内存中修改。
- 同一浏览器配置下，同一协议、域名和端口共享一份台账。换浏览器、域名、端口或从 HTTP 切到 HTTPS 都不会自动同步。清空站点数据或关闭隐私窗口可能导致数据丢失。多人共用电脑时请分开浏览器配置。
- 在「文具台账」导出 JSON 可迁移数据。可导入本地版导出的工具和设置。导入成功后会替换本页台账，导入前请先备份。**JSON 含私人备注和账单，请勿作为分享报告发布。**
- 分享默认隐藏昵称、工具名和单项金额，保留总额、评分与统计。项目很少时汇总也可能暴露价格，分享前请检查文件。

## 怎么算的

| 指标 | 计算方法 |
| --- | --- |
| 订阅现金支出 | 月付乘 12 年化，年付除 12 折月，排除退订和套餐附属项 |
| 买断支出 | 原价计入历史投入，原价除以预计使用月数计入月均成本 |
| 单次使用成本 | 月均成本除以每周次数 × 52 ÷ 12 得到的月均使用次数，零次单列 |
| 预计年省 | 退订按年化现金支出，降档假设目标月费减半并按分取整，二手硬件不计入 |
| 币种 | 用可编辑的参考汇率折算人民币，无实时行情，缺少汇率时不计入人民币合计 |

差生指数为 0 至 100 分，分数越高代表投入与使用越失衡。闲置占 30%，配置与工作时间占 25%，功能重叠占 20%，单次使用成本占 15%，装备与活跃度占 10%。缺少数据的维度跳过后按比例分配权重。Git 提交量仅作趣味参考，无法全面衡量工作产出。报告会列出实际参与评分的维度和依据。

## 本地开发与验证

需要 Python 3.10+，推荐 3.12。FastAPI、Jinja2、原生 JavaScript 和 Pillow 共用一个服务，无需 Node 构建。Linux 裸机生成中文 PNG 时请安装 Noto CJK 字体，Dockerfile 已包含。

```bash
python -m venv .venv
# macOS / Linux 可用 python3 创建环境，再执行
source .venv/bin/activate
# Windows PowerShell 改用 .\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
python -m pytest -q
python -m pencilcase_audit --no-browser
```

打开 http://127.0.0.1:8765 ，按 Ctrl+C 停止。也可用 Windows 的 `.\start.ps1` 或 macOS/Linux 的 `bash start.sh` 启动。切换分支后请重新安装当前分支的依赖。

可选的端到端检查使用已安装的 Google Chrome，在独立浏览器上下文里启动临时服务，默认占用 18765 端口，测试输出写入被 Git 忽略的 `out/screenshots/`。

```bash
python -m pip install playwright
python scripts/check_web.py
```

- `src/pencilcase_audit/core/` 负责计费、重叠度、评分、文案和模拟。权重与阈值在 `config.py`。
- `web/` 提供页面、浏览器存储和无状态接口，`storage/models.py` 定义输入模型。
- `resources/` 存放预设、演示数据和文案，`export/` 生成可下载的报告。
- `tests/` 覆盖业务与接口，`.github/workflows/web.yml` 在 Linux 上运行测试并检查容器启动、账单计算及 PNG 导出。

采用 [MIT 许可证](LICENSE)。
