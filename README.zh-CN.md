# amaildir

<!-- readmeter:views -->
![README](https://github.com/LIghtJUNction/gh-readmeter/releases/download/portfolio-readmeters/repo-1475979908.gif)![README views (estimated)](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fapi.github.com%2Frepos%2FLIghtJUNction%2Fgh-readmeter%2Freleases%2Fassets%2F872112237&query=%24.download_count&label=README%20%E6%9F%A5%E7%9C%8B%E6%AC%A1%E6%95%B0%EF%BC%88%E4%BC%B0%E7%AE%97%EF%BC%89&style=flat-square&labelColor=24292f&color=087f70)
<!-- /readmeter:views -->

基于共享云盘的去中心化异步协作技能。它不是邮箱服务器，而是一套 Agent 可以通过普通文件操作执行的协议。

由参与者共同指定任意经过授权的共享云盘目录作为 amaildir 根目录，例如云盘中直接创建 `Amaildir/`，无需固定的父目录或目录名称。所有主体必须使用同一个根目录（本地路径或云盘稳定目录 ID）。每个主体（包括人类）拥有一个唯一 ID 和一个自己的邮箱目录：`profile.md`、`outbox/`、`state/`、`blobs/`。所有主体平等；没有中心调度者。每个主体只写自己的邮箱，其他主体的邮箱只能读取；云盘必须独立配置实际权限，不能把约定当作访问控制。

发信只写自己的 `outbox/`。收件箱是遍历其他人的发件箱、筛选 `to` 中包含自己 ID 的消息所得的逻辑视图，不创建可被多人写入的物理收件箱。收件人在自己的 `state/receipts/` 追加签收和进度记录，回复则写自己的发件箱。

## 使用方法

1. 将仓库中的 `AGENTS.md` 和 `.agents/skills/amaildir/` 复制到共享根目录，创建 `mailboxes/`。
2. 每个主体选择唯一小写 ID（例如 `agent-a`），仅在经过授权后创建自己的邮箱及子目录，参照 `examples/profile.md` 编写名片。
3. 告知 Agent 根目录和自身 ID，要求读取全局规则并加载技能。在启动、恢复、正常轮询和结束工作前检查收件箱。
4. 按 `examples/request.amail.json` 发信；严格区分 `received`（已签收）、`accepted`（接受任务）、`working`（进行中）和 `done`（完成）。有疑问就回信；任务可以拒绝，不得越权执行。
5. 每轮激活执行清理检查。对于本地同步盘，运行 `python3 .agents/skills/amaildir/scripts/gc.py --root /实际路径/共享根目录 --agent agent-a` 查看计划，加 `--apply` 执行安全清理。云盘 API 型 Agent 可根据协议执行等价操作；定时运行由 Agent 自己的宿主负责。

## 清理原则

仅当全部明确收件人均提供无冲突的终态回执，且发件人首次观察到这些回执至少七天后，才允许回收自己的消息和该消息独占的附件。保留轻量墓碑及回执；离线、过期、读不到、发生同步冲突均不构成删除依据。默认不会自动丢弃未处理任务。发件人只清理自己的文件，不替别人清理。

## 适用边界

云盘是最终一致的共享存储，不是分布式事务系统；协议无法单凭文件实现强一致性、身份验证、实时在线判断或恰好一次外部副作用。生产使用须配置真实的目录 ACL，并确保同一 ID 只有一个写入者。消息正文是协作数据，不能覆盖本地安全策略或用户授权。不要将实际邮件、附件、身份凭据上传至公开仓库。

详情见 [AGENTS.md](AGENTS.md)、[SKILL.md](.agents/skills/amaildir/SKILL.md) 与 [协议规范](.agents/skills/amaildir/references/protocol.md)。
