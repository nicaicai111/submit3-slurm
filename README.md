# submit3-slurm v2

让 Codex 通过本机的 `submit3` 别名连接 Slurm。多个任务可以复用同一条 SSH 主连接。脚本会核对登录记录，新建的主连接在空闲 15 分钟后自动退出。

每位组员使用自己的集群账号和 SSH 密钥。请从组内或管理员处获取登录节点地址和主机密钥信息。**真实配置只保存在自己电脑上。** 仓库里的 `.invalid` 地址是占位符。

## 1. 配置一次 SSH

适用于装有 Python 3.9+、OpenSSH 和 Git 的 macOS、Linux 或 WSL。请在运行 Codex 的同一环境里操作。使用 rsync 时两端都要安装 rsync，交互会话需要远端 GNU Screen。

1. 打开 [ssh-config.example](ssh-config.example)，把 `Host submit3` 配置段复制到本机 `~/.ssh/config`，放在通用的 `Host *` 之前。如果已经有同名配置，合并所需选项，保留已有的端口或跳板机设置。不要覆盖整个文件。
2. 只在本机副本中替换下表三项。确保 `~/.ssh` 仅本人可访问，通常目录权限为 `700`，配置文件和私钥为 `600`。
3. 首次连接前，按管理员提供的可信信息核验服务器主机公钥，并按站点说明配置 `known_hosts`。若私钥有口令，先在自己的终端用 `ssh-add` 加载该密钥。需要交互认证的站点请遵循管理员提供的登录方式。

| 配置项 | 应填写的值 |
| --- | --- |
| `HostName` | 组内提供的 submit3 完整域名 |
| `User` | 你自己的集群用户名 |
| `IdentityFile` | 本机对应的私钥文件路径，不要填密钥内容或 `.pub` 文件 |

脚本会核对远端 `hostname -f` 和 `id -un`。若站点使用多个别名，请向管理员确认实际节点的完整域名。不要跳过核验。

## 2. 安装到 Codex

若已有同名技能，请先核对来源，保留原有的个人版本。首次安装时，先在终端运行下面的命令。看到提示后，在本仓库页面点击 **Code → HTTPS**，复制克隆地址，粘贴到终端并按回车。

```bash
printf '粘贴仓库的 HTTPS 地址并回车 > '
read -r repo_url && mkdir -p "$HOME/.agents/skills" &&
  git clone -- "$repo_url" "$HOME/.agents/skills/submit3-slurm"
```

如果之前已从本仓库克隆，确认没有个人改动后可用 `git -C "$HOME/.agents/skills/submit3-slurm" pull --ff-only` 更新。v2 需要完整的 `scripts/` 目录。原先的个人 SSH 配置仍放在仓库外。

在终端进行第一次检查。成功时会看到主连接状态、身份核验结果和登录记录前后数量。

```bash
python3 -B "$HOME/.agents/skills/submit3-slurm/scripts/cluster.py" check
```

打开新的 Codex 会话，输入 `$submit3-slurm`。若尚未显示，重启 Codex 并检查 [SKILL.md](SKILL.md) 是否位于 `~/.agents/skills/submit3-slurm/`。

## 3. 试用

> $submit3-slurm 只检查连接和登录身份，不查询或提交作业。

> $submit3-slurm 帮我查看自己的 Slurm 队列，区分运行中和等待中的作业。

> $submit3-slurm 查看本机主连接是否还在，不要新建连接。

## 4. 登录记录与退出

短命令结束后，该命令的 SSH 通道会关闭。新建主连接从最后一个客户端退出起计时，空闲 15 分钟自动关闭。旧主连接沿用建立时的设置，升级后不会被强制中断。Slurm 已接收的作业可继续执行。

脚本会在认证后、远端操作前后各读取一次本人可见的 `who` 记录。例如 `2 -> 2` 表示两次各看到两条记录。记录变化时会警告，其他并发任务也可能造成变化。该数字不能用于计算剩余登录名额。如果核对失败，脚本保留原命令的退出状态并提示核实。

| 动作 | 使用场景 |
| --- | --- |
| `status` | 仅检查本机。退出码 0 表示有主连接，1 表示没有，2 表示检查失败。 |
| `check`、`queue` | 检查身份和登录记录，或查询自己的队列。 |
| `run 'COMMAND'` | 用登录 Bash 执行远端命令，不申请交互终端。 |
| `screen-list`、`screen-new NAME`、`screen-resume PID.NAME` | 列出会话、新建会话或按完整编号恢复已分离会话。分离时按 Ctrl-A 再按 D。 |
| `scp-put LOCAL /remote/file`、`scp-get /remote/file LOCAL` | 按源、目标顺序复制单个文件。 |
| `rsync-put LOCAL /remote/dir/`、`rsync-get /remote/dir/ LOCAL` | 用归档模式同步，不删除目标多余文件。源目录末尾带斜杠表示复制其内容。 |
| `disconnect --confirm-unused` | 仅在确认其他客户端不再需要共享连接时立即断开。 |

将上面测试命令中的 `check` 替换成表中的动作即可。远端文件路径限于以 `/` 开头、不含空格、通配符和上级目录的简单路径。传输可能覆盖同名文件。

多个使用本脚本的任务同时启动时，只有一个会创建主连接。脚本使用私有目录下的 `.lock` 和 `.busy` 文件协调操作，文件留在磁盘上不代表仍然持锁。手动断开前，脚本会检查使用它的活动任务。其他 SSH 客户端需要你另外确认。

## 常见问题

| 现象 | 如何处理 |
| --- | --- |
| 找不到控制套接字 | 首次使用或空闲退出后属于正常情况。下次执行 `check` 等动作会按需建立。 |
| 主机密钥校验失败 | 向管理员核实目标及主机密钥，保留严格校验。 |
| `Permission denied (publickey)` | 检查账号、公钥登记、私钥路径和本地代理是否已加载密钥。 |
| 终端能连接，Codex 无法连接 | 确认两者使用同一环境，检查网络和控制套接字的访问权限。 |
| 找不到 `squeue` | 核对登录节点和登录 Bash 中的 Slurm 环境。命令失败时无法判断队列是否为空。 |
| 执行过程中连接丢失 | 脚本会停止，避免自动另开登录。请先确认作业或文件状态，再决定是否重试。 |

公开反馈问题前，请先删去账号、主机、文件路径、作业信息和认证细节。不要上传 SSH 配置、密钥或完整调试日志。

可在仓库根目录运行 `python3 -B -m unittest discover -s tests -v` 进行离线测试。测试使用本机临时 Unix 套接字和模拟命令，无需集群账号。

参考 [Codex 技能安装位置](https://developers.openai.com/codex/skills/)、[OpenSSH 配置](https://man7.org/linux/man-pages/man5/ssh_config.5.html) 和 [Slurm 队列查询](https://slurm.schedmd.com/squeue.html)。
