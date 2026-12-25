# submit3-slurm

让 Codex 通过本机的 `submit3` 别名复用 SSH 连接，检查登录节点、查询自己的 Slurm 作业，并按需恢复 GNU Screen 会话。

每位组员使用自己的集群账号和 SSH 密钥。请从组内或管理员处获取登录节点地址和主机密钥信息。**真实配置只保存在自己电脑上。** 仓库里的 `.invalid` 地址是占位符。

## 1. 配置一次 SSH

适用于装有 OpenSSH 和 Git 的 macOS、Linux 或 WSL。请在运行 Codex 的同一环境里操作。

1. 打开 [ssh-config.example](ssh-config.example)，把 `Host submit3` 配置段复制到本机 `~/.ssh/config`，放在通用的 `Host *` 之前。如果已经有同名配置，合并所需选项，保留已有的端口或跳板机设置。不要覆盖整个文件。
2. 只在本机副本中替换下表三项。确保 `~/.ssh` 仅本人可访问，通常目录权限为 `700`，配置文件和私钥为 `600`。
3. 首次连接前，按管理员提供的可信信息核验服务器主机公钥，并按站点说明配置 `known_hosts`。若私钥有口令，先在自己的终端用 `ssh-add` 加载该密钥。需要交互认证的站点请遵循管理员提供的登录方式。

| 配置项 | 应填写的值 |
| --- | --- |
| `HostName` | 组内提供的 submit3 完整域名 |
| `User` | 你自己的集群用户名 |
| `IdentityFile` | 本机对应的私钥文件路径，不要填密钥内容或 `.pub` 文件 |

先在本机终端测试一次。成功时应显示预期的节点名和你的集群用户名。

```bash
ssh submit3 'hostname -f && id -un'
```

## 2. 安装到 Codex

若已有同名技能，请先核对来源，保留原有的个人版本。首次安装时，先在终端运行下面的命令。看到提示后，在本仓库页面点击 **Code → HTTPS**，复制克隆地址，粘贴到终端并按回车。

```bash
printf '粘贴仓库的 HTTPS 地址并回车 > '
read -r repo_url && mkdir -p "$HOME/.agents/skills" &&
  git clone -- "$repo_url" "$HOME/.agents/skills/submit3-slurm"
```

打开新的 Codex 会话，输入 `$submit3-slurm`。若尚未显示，重启 Codex 并检查 [SKILL.md](SKILL.md) 是否位于 `~/.agents/skills/submit3-slurm/`。

## 3. 试用

> $submit3-slurm 只检查连接和登录身份，不查询或提交作业。

> $submit3-slurm 帮我查看自己的 Slurm 队列，区分运行中和等待中的作业。

> $submit3-slurm 检查现在是否可以安全断开主连接，若没有其他任务在用就断开。

技能默认保留 SSH 主连接，后续任务可以复用。手动检查用 `ssh -O check submit3`。确认没有其他任务依赖它后，可用 `ssh -O exit submit3` 关闭。

## 常见问题

| 现象 | 如何处理 |
| --- | --- |
| 找不到控制套接字 | 首次使用前可能尚未建立主连接。普通 SSH 测试不会主动建立持久连接，技能会按需建立。 |
| 主机密钥校验失败 | 向管理员核实目标及主机密钥，保留严格校验。 |
| `Permission denied (publickey)` | 检查账号、公钥登记、私钥路径和本地代理是否已加载密钥。 |
| 终端能连接，Codex 无法连接 | 确认两者使用同一环境，检查网络和控制套接字的访问权限。 |
| 找不到 `squeue` | 核对登录节点和登录 Bash 中的 Slurm 环境。命令失败时无法判断队列是否为空。 |

公开反馈问题前，请先删去账号、主机、文件路径、作业信息和认证细节。不要上传 SSH 配置、密钥或完整调试日志。

参考 [Codex 技能安装位置](https://developers.openai.com/codex/skills/)、[OpenSSH 配置](https://man7.org/linux/man-pages/man5/ssh_config.5.html) 和 [Slurm 队列查询](https://slurm.schedmd.com/squeue.html)。
