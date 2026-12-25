---
name: submit3-slurm
description: 通过本机 SSH 别名 submit3 连接 Slurm 登录节点，复用 SSH 主连接、查询本人作业、管理指定的 screen 会话。用于用户要求连接 submit3 或在该节点上操作 Slurm 的任务。
---

# 连接 submit3

仅使用本机已配置的 `submit3`。不猜测主机名、用户名或密钥路径，不切换到其他登录节点或调度器。配置缺失时，引导用户按 [README](README.md) 在本地填写并核验。不要索取、保存或代填密码、私钥和验证码。

## 检查并复用连接

1. 首次使用或配置变化时，在本机运行以下命令。只在本地核对结果，不在答复或公开日志中复述账号、主机全名、密钥路径或套接字路径。

   ```bash
   ssh -G -T submit3 | awk '$1 ~ /^(hostname|user|port|identityfile|identitiesonly|batchmode|stricthostkeychecking|controlpath)$/'
   ```

   如果别名未配置、仍含示例值、主机密钥严格检查或批处理模式未开启，先停止并提示用户检查本机配置。确认控制套接字位于本人私有目录，按目标主机、端口和用户隔离。遇到主机密钥异常时请用户向管理员核实，保留原有记录。

2. 先执行 `ssh -O check submit3`。主连接可用时直接复用。仅在确认主连接不存在时执行以下两条命令。若是权限、沙箱或套接字异常，先解决该问题，避免并行创建连接。

   ```bash
   ssh -fN -o ControlMaster=yes -o ControlPersist=yes submit3
   ssh -O check submit3
   ```

3. 用 `ssh submit3 'hostname -f && id -un'` 核对实际节点和远端身份。若与本机配置不符且没有已确认的别名映射，停止后续操作。只要求测试连接时，到这里结束。

区分本地网络或套接字权限、主机密钥校验、用户认证和远端命令错误。沙箱拒绝时只申请本次所需的权限。密钥认证失败时先检查本机配置和代理状态，必要时请用户在自己的终端完成认证。

## 在已核对的节点上操作

用户要求查询本人作业时，用远端登录 Bash 加载 Slurm 环境。以下命令在远端取得用户名。

```bash
ssh submit3 'bash -l -s' <<'REMOTE'
account=$(id -un) || exit 1
squeue -u "$account"
REMOTE
```

仅当命令成功且没有作业行时，才能报告当前未列出作业。若找不到 `squeue`，按站点文档核对登录环境。提交、修改和取消作业都须有对应的用户授权，操作前核对目标与资源。

通过 `sbatch` 提交的作业无需保持交互终端。若用户需要可恢复的交互会话，先用 `ssh submit3 'screen -ls'` 查看会话。确认名称后，用 `ssh -tt submit3 'screen -r TASK_NAME'` 恢复已分离的目标会话，或用 `ssh -tt submit3 'screen -S TASK_NAME'` 创建新的任务会话。将 `TASK_NAME` 换成简短、唯一的字母数字或连字符名称。不要强制接管已附着的会话。用 `Ctrl-A` 再按 `D` 分离并保留工作。

## 断开

默认保留共享主连接。`ssh -O check submit3` 只能检查主连接状态，不能证明没有其他客户端。仅在用户明确要求完全断开、确认没有其他任务依赖它后，执行 `ssh -O exit submit3`，再用 `ssh -O check submit3` 确认主连接已关闭。不要因此终止远端作业或其他会话。
