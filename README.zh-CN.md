<h1 align="center">solo-baton</h1>

<p align="center">
一人公司的指挥棒，一个 Claude Code skill。<br>
Claude 定计划、做验收，Codex 命令行用你的 ChatGPT 订阅干整件活。
</p>

<p align="center">
<a href="LICENSE"><img alt="许可：Apache 2.0" src="https://img.shields.io/badge/license-Apache%202.0-1F5C88"></a>
<a href="CHANGELOG.md"><img alt="版本 0.1.0" src="https://img.shields.io/badge/version-0.1.0-1F5C88"></a>
<br>
<a href="README.md">English</a>
</p>

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/flow-dark.zh.svg">
  <img alt="一件活怎么走：Claude 定计划，写进任务文件夹；baton check 拦下禁用词、密钥、数据文件和链接；Codex 命令行用 ChatGPT 订阅干活，按额度配速；Claude 拿原始出处核对结论，写 verdict.md。重要成品再手动交 Gemini 终审。所有会话共用最多同时两件的上限、撞上限后的等待和同一本账。" src="assets/flow-light.zh.svg">
</picture>

Claude 定计划、写 prompt，把整件活派给用 ChatGPT 订阅登录的 Codex 命令行；重要成品再交给 Gemini 终审，这一步手动做。派活按订阅自己的额度配速，发出前在本机过滤。结果要 Claude 核对过、写了验收结论才算数。

适合同时订了 Claude 和 ChatGPT、一个人做一家公司的研究、申请书、代码和业务的人。

## 安装
需要 macOS 或 Linux 上的 Python 3.9 以上、Claude Code，以及用 ChatGPT 账号登录的 Codex 命令行。不用装别的包。
```bash
codex login   # 只登一次，用 ChatGPT 账号
git clone https://github.com/arete-robotics/solo-baton ~/.claude/skills/solo-baton
python3 ~/.claude/skills/solo-baton/scripts/baton.py init
```
`init` 会写 `~/.solo-baton/config.env`（模型、同时几件、配速阈值）和一个空的 `~/.solo-baton/blocklist.txt`。第一件活之前，把客户、供应商和保密项目的名字写进禁用词表。

想在命令行里直接用 `baton`：
```bash
pip install -e ~/.claude/skills/solo-baton
```

## 快速上手
在 Claude Code 里：
```text
/solo-baton delegate: 列出今年发布的开源手部姿态模型，每个写许可和链接
```
Claude 建任务文件夹、做检查、放后台跑；跑完先拿原网页核对至少三处，再写 `verdict.md`。

手动做也是这几步：
```bash
baton new ~/work/lit-search --level complex --line research --owner me
# 填满 ~/work/lit-search/prompt.md 里每个 <<...>>
baton check ~/work/lit-search
baton run ~/work/lit-search      # 等空槽、等额度
# 拿原始出处核对 answer.md，再填 ~/work/lit-search/verdict.md
baton accept ~/work/lit-search   # 没跑成功、verdict.md 没填，就不放行
```

`baton status` 和 `baton check` 的输出：

![终端输出：baton status 显示 5 小时窗口和本周用量以及配速；baton check 拒绝一个有禁用词、密钥和视频文件的文件夹](assets/status.svg)

一家公司有几个会话或几个账号同时干活时，共用一块任务板：
```bash
baton board init ~/work/board.md
baton board claim ~/work/board.md T1 research-session
baton board watch ~/work/board.md   # 每 60 秒查一次，任务板改了就返回
```

设置和共享状态放在 `~/.solo-baton`；想放别处就设 `BATON_HOME`。用同一个 `BATON_HOME` 的会话共用并发上限和等待。

## 产出
每个任务文件夹最后有：

| 文件 | 内容 |
|:---|:---|
| `prompt.md` | 按模板写的 prompt：背景、材料、步骤、输出格式、完成标准、不许做的事 |
| `task.env` | `LEVEL`、`EFFORT`、`SEARCH`、`URGENT`、`SANDBOX`、`CWD`、`LINE`、`OWNER` |
| `answer.md` | 最近一次成功运行时 Codex 最后的回答 |
| `run.log` | 最近一次运行时 Codex 命令行输出的全部内容，可能含 prompt 里的文字 |
| `done.json` | 结果、运行编号、分钟、token、Codex 对话 id、跑完后的 5 小时和本周用量 |
| `verdict.md` | 验收人写：哪条对过哪个出处，用了什么，没用什么 |

每次运行结束，`~/.solo-baton/ledger.tsv` 加一行：结束时间（UTC，到秒）、任务、线、验收人、模型、档位、结果（`ok`、`limit` 或 `failed`）、分钟、token、跑完后的本周和 5 小时用量。重试会再加一行；日志里读不到的字段留空。

## 多出来的东西
在借鉴来的做法之上，solo-baton 多出五点：

- **按订阅额度配速**。读 Codex 自己记的 5 小时和本周用量。本周用量比时间进度快出超过 15 个百分点（`PACE_GAP`）时，只开标了急的任务，一周的额度用满一周。不管急不急，5 小时窗口到 85% 都要等，本周到 98% 就停。
- **跨会话的并发上限和共享等待**。默认用同一个 `BATON_HOME` 的会话同时最多两件 baton 派出的活，不管哪个会话派的。撞上额度后读出 "try again at" 的时间，读不到就等 30 分钟；这些会话都等到那时再试，不会马上重试。
- **发出前过滤**。这是兜底，不是保证。任务文件夹里的文件或文件名有禁用词、像密钥的字符串，或者有列表里的数据或模型文件、超过 3 MB 的文件、二进制或非 UTF-8 文件、链接，或者 prompt 还有没填的占位符，就不发。派活时会传入关掉 Codex 自带浏览器和电脑操作工具的设置。
- **每件活留痕**。每次运行结束都有 `done.json` 和一行账本，成功了还有回答；没跑成功、`verdict.md` 没填，`baton accept` 不放行。
- **几个会话、几个账号共用一块任务板**。开工前先认领，认领时加锁，两个会话抢不到同一件。任务板文件一改，空闲的会话就会收到通知，每件活只有一个验收人。任务板是会话之间的约定，`baton run` 不读它。

借鉴的做法来自 [codex-plugin-cc](https://github.com/openai/codex-plugin-cc)（整件外包、后台任务）和 [PAL MCP](https://github.com/BeehiveInnovations/pal-mcp-server) 的 clink 和 consensus（命令行子代理、多模型投票）。按模型长处分工来自 [ccg-workflow](https://github.com/fengshao1227/ccg-workflow)，换一家模型做评审来自 [ARIS](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep)。

Gemini 是手动的一步：Claude 在 `prompt.md` 旁边写 `gemini_prompt.md`，`baton check` 会检查它，你贴进 Gemini 应用，把回答存成 `gemini_review.md`。不假定有 Gemini 命令行。

## 一个人的实测
作者账本，2026 年 12 月 13 日到 15 日：一个人，Codex 走 ChatGPT 订阅，三天。去掉了一次 6 秒的工具自测。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/runs-dark.zh.svg">
  <img alt="59 次 Codex 运行按时间排成一行的点图。12 月 13 日早上 31 分钟里跑了 40 次，38 次撞上额度上限；加上并发上限和共享等待之后，当天又撞了 2 次、晚上 1 次；最后一次撞上限之后，9 次全部完成。" src="assets/runs-light.zh.svg">
</picture>

- 24 件活跑了 59 次，完成 18 件。
- 第一天早上几个会话同时派活：31 分钟里跑了 40 次，38 次撞上额度上限。并发上限和共享等待是那天早上之后加的。
- 12 月 13 日晚上最后一次撞上限之后，9 次全部完成。
- 完成的 18 次：用时中位数 8.7 分钟，token 中位数 160,246。

这是一个人三天的数，不是基准测试。

## 局限
- Codex 只走你自己的 ChatGPT 订阅，不支持 API 计费；baton 不检查 Codex 命令行用的是哪个账号、怎么计费。Codex 会继承你当前的环境变量。
- 过滤只认词和格式，不懂意思，认不全所有数据文件、模型、密码和个人信息，也只查任务文件夹，不查代码任务用的仓库副本。往里放什么，还是你自己定。
- 额度从 Codex 的会话日志读。坏记录会跳过，读不到的窗口显示 `unknown`。日志格式一变，配速就失效，要等更新；并发上限和共享等待照常。
- 在 macOS 上用 Python 3.12 和 3.14 测过，Linux 应该能用。暂不支持 Windows。

## 代码任务和退出码
代码任务设 `SANDBOX=workspace-write`，`CWD` 指向仓库的一份副本。baton 先解析真实路径，副本文件夹自己的名字要含 `COPY_MARK`（默认 `gpt_`）。想再要求所有副本都在同一个文件夹下面，就在 `config.env` 里设 `COPY_ROOT`。baton 证明不了一个文件夹真是副本，副本要你自己建。

`baton check`、`run`、`queue`、`add` 和 `accept` 的退出码：0 是成功；1 是任务失败、这件任务或队列已经在跑，或者验收没过；2 是检查没过或输入被拒；3 是本周额度到了上限，停了新任务。

## 引用
```bibtex
@software{liu2026solobaton,
  author = {Liu, Zhao},
  title  = {solo-baton: a conductor's baton for a one-person company},
  year   = {2026},
  url    = {https://github.com/arete-robotics/solo-baton}
}
```

## 许可
Apache License 2.0，见 [LICENSE](LICENSE) 和 [NOTICE](NOTICE)。Claude、ChatGPT、Codex 和 Gemini 是各自所有者的商标，本项目和它们没有关系。
