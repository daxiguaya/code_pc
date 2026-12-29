# SAProuter Certificate Renewal — Linux 手动续期操作手册

**适用范围：** Linux、单台 SAProuter、命令行启动、使用 `sapgenpse` 手动 CSR 续期  
**依据：** SAP Note 3750039（SAProuter CA 迁移）  
**新 PSE 文件：** `local_new.pse`

> **重要说明**
>
> 本文按当前环境整理。实际的 `SECUDIR`、`SNC_LIB`、运行账户、DN 和启动参数必须以服务器现状为准。命令中的尖括号内容均为占位符，不可原样执行。先在独立文件中完成新 PSE 处理和验证，再安排生产切换。
>
> SAP Note 3750039 的关键要求：手动续期时，导入新证书响应后，还必须将 SAP 页面在 Certificate Response 步骤中提供的**旧 SAProuter Root CA**导入当前 PSE。提交 CSR 时出现 Root CA changed 警告是迁移提醒，不代表 CSR 失败。

## 1. 操作前检查

使用 SAProuter 实际运行账户登录：

```bash
whoami
id

echo "SECUDIR=$SECUDIR"
echo "SNC_LIB=$SNC_LIB"
echo "LD_LIBRARY_PATH=$LD_LIBRARY_PATH"

ps -ef | grep '[s]aprouter'
command -v saprouter
command -v sapgenpse

ls -lah "$SECUDIR"/local.pse "$SECUDIR"/cred_v2
```

如果 `SECUDIR` 为空，不要猜目录；先从现有启动脚本、进程环境或运行配置确认实际 PSE 目录。

检查当前证书并记录原 DN、Issuer、有效期，以及原 SAProuter 启动命令（尤其是 `-K` 参数）：

```bash
sapgenpse get_my_name -v
sapgenpse get_my_name -n validity
sapgenpse get_my_name -v -n Issuer
```

## 2. 备份生产文件

```bash
BACKUP="/var/backups/saprouter_$(date +%Y%m%d_%H%M%S)"
mkdir -p "$BACKUP"
chmod 700 "$BACKUP"

cp -p "$SECUDIR/local.pse" "$BACKUP/"
cp -p "$SECUDIR/cred_v2" "$BACKUP/"
[ -f "$SECUDIR/saprouttab" ] && cp -p "$SECUDIR/saprouttab" "$BACKUP/"

echo "Backup: $BACKUP"
ls -lah "$BACKUP"
```

同时备份实际启动脚本和环境变量配置。备份目录应限制访问；PSE 和 `cred_v2` 都是敏感安全文件。

## 3. 生成新 PSE 和 CSR

在当前 SAProuter 工作目录生成新文件，保留生产 `local.pse` 不变。以下示例使用 4096 bits；DN 必须使用 SAProuter 注册信息中的原有正确 Distinguished Name：

```bash
umask 077

sapgenpse get_pse \
  -v \
  -a sha256WithRsaEncryption \
  -s 4096 \
  -r certreq \
  -p local_new.pse \
  "<原有 SAProuter Distinguished Name>"

ls -l local_new.pse certreq
```

按提示设置新 PSE 密码。不要把真实密码写入共享文档或 Shell 历史。将 `certreq` 完整内容（包括 BEGIN/END 标记）提交到 SAP for Me。

## 4. 在 SAP for Me 提交 CSR

入口：[SAProuter Certificate Application](https://me.sap.com/app/saproutercertificate)

1. 登录具有 SAProuter 证书管理权限的 S-user。
2. 选择对应 SAProuter。
3. 选择 **Submit CSR**。
4. 粘贴 `certreq` 的完整内容并提交。

如果出现：

> The SAProuter Root CA Certificate has been changed. Please ensure you follow the instructions of Step 3 (Certificate Response) to the end ...

这是 CA 迁移提醒，不代表 CSR 申请失败。手动流程必须继续完成 Step 3 的全部步骤。

## 5. 保存并导入新证书响应

将 SAP 返回的完整 Certificate Response 保存为当前目录中的 `srcert`，然后执行：

```bash
sapgenpse import_own_cert \
  -c srcert \
  -p local_new.pse
```

按提示输入新 PSE 密码，确认导入成功。

## 6. 导入旧 SAProuter Root CA（关键步骤）

返回 SAP for Me 的 **Step 3 — Certificate Response**，找到页面提供的**旧 SAProuter Root CA**证书内容。完整复制并保存为：

```text
old_saprouter_root_ca.crt
```

必须使用 SAP 页面提供的证书，不要从其他网站自行下载同名证书。然后执行：

```bash
sapgenpse maintain_pk \
  -a old_saprouter_root_ca.crt \
  -p local_new.pse
```

按提示输入 PSE 密码。不要删除 PSE 中已有的其他信任证书，也不要把旧 Root CA 与新 Certificate Response 混淆。

## 7. 验证新 PSE

**注意：** 当前新文件名是 `local_new.pse`。执行检查前必须确保工具读取的是新 PSE，而不是生产目录下旧的 `local.pse`。可在隔离的 SECUDIR 检查目录中检查，或使用当前 sapgenpse 版本支持的显式 PSE 路径方式。

```bash
sapgenpse get_my_name -v -n Issuer
sapgenpse get_my_name -n validity
sapgenpse maintain_pk -l -p local_new.pse
```

核对新证书 Issuer、有效期、Subject/DN，并确认旧 Root CA 已在 PSE 信任列表中。若命令默认读取 `SECUDIR/local.pse`，不能把旧证书的输出误当成新 PSE 验证结果。

## 8. 生产切换前检查

- [ ] 已安排维护窗口并通知相关使用方。
- [ ] 已记录原启动命令、运行账户、SECUDIR、SNC_LIB、LD_LIBRARY_PATH 和工作目录。
- [ ] 旧证书仍有效，备份文件可读。
- [ ] 新证书响应及旧 Root CA 均已成功导入新 PSE。
- [ ] 新 PSE DN 与 SAProuter 注册信息及原启动参数一致。

## 9. 切换 PSE 和创建凭据

使用当前环境实际使用的停止方式停止 SAProuter，并确认进程退出。不要假设 `saprouter -s` 一定适用于所有启动方式。

下面的路径和账户必须替换为真实值；`NEW_PSE_DIR` 只是变量名，不要求创建名为 WORKDIR 的目录：

```bash
PRODDIR="<实际生产 SECUDIR>"
NEW_PSE_DIR="<local_new.pse 当前所在目录>"

# SAProuter 停止并确认进程退出后执行
ps -ef | grep '[s]aprouter'

# 保留原生产文件（BACKUP 必须是第 2 节实际创建的目录）
mv "$PRODDIR/local.pse" "$BACKUP/local.pse"
[ -f "$PRODDIR/cred_v2" ] && mv "$PRODDIR/cred_v2" "$BACKUP/cred_v2"

cp "$NEW_PSE_DIR/local_new.pse" "$PRODDIR/local.pse"
chown <运行账户>:<运行组> "$PRODDIR/local.pse"
chmod 600 "$PRODDIR/local.pse"
```

切换到 SAProuter 实际运行账户，确保环境变量指向生产目录和正确的 SAP Cryptographic Library：

```bash
export SECUDIR="<实际生产 SECUDIR>"
export SNC_LIB="<实际 sapcrypto.so 路径>"

sapgenpse seclogin \
  -p local.pse \
  -O "<SAProuter Linux 运行账户>"

ls -l "$SECUDIR/local.pse" "$SECUDIR/cred_v2"
chmod 600 "$SECUDIR/local.pse" "$SECUDIR/cred_v2"
```

按提示输入 PSE 密码。若确实需要删除旧 credential，先核实凭据编号和影响范围；不要猜编号，也不要删除其他应用使用的凭据。确认新 `cred_v2` 属于 SAProuter 运行账户。

## 10. 启动和最终验证

恢复原有环境变量，并使用**原有 SAProuter 启动命令和参数**。不要未经核对照搬以下示例：

```bash
export SECUDIR="<实际生产 SECUDIR>"
export SNC_LIB="<实际 sapcrypto.so 路径>"

# 使用原有启动参数，不要擅自改变 -K DN 或路由参数
nohup saprouter <原有启动参数> > saprouter.log 2>&1 &

saprouter -l
ps -ef | grep '[s]aprouter'
tail -100 saprouter.log

sapgenpse get_my_name -v -n Issuer
sapgenpse get_my_name -n validity
```

最后在 SAP for Me 检查 SAProuter 状态，并实际测试 SAP Remote Connectivity。

## 11. 回滚方案

如果新 PSE 无法加载、凭据创建失败或连接测试不通过：

1. 停止 SAProuter。
2. 保留失败的新 PSE 和日志用于分析。
3. 从备份目录恢复原 `local.pse` 和 `cred_v2`。
4. 恢复原文件属主、权限、环境变量、启动目录及启动参数。
5. 重新启动 SAProuter。
6. 验证旧证书仍有效，并测试 SAP Remote Connectivity。

回滚仅适用于旧证书尚未过期且旧凭据仍可用的情况。不要覆盖唯一备份。

## 12. 完成检查清单

- [ ] 新 PSE 密钥长度至少 3072 bits（建议 4096 bits）。
- [ ] 新 Certificate Response 导入成功。
- [ ] 旧 SAProuter Root CA 导入成功。
- [ ] 新证书 Issuer 和有效期正确。
- [ ] 新 `cred_v2` 创建成功。
- [ ] 文件属主和权限正确。
- [ ] SAProuter 正常启动且状态正常。
- [ ] SAP Remote Connectivity 测试成功。
- [ ] 原始 PSE 和凭据备份保留。

## 官方参考资料

- SAP Note 3750039 — New SAProuter CA。
- [SAProuter 官方页面](https://support.sap.com/en/tools/connectivity-tools/saprouter.html)
- [SAP Trust Center Services](https://support.sap.com/en/offerings-programs/support-services/trust-center-services.html?anchorId=section_234581657)
- [SAProuter Certificate Application](https://me.sap.com/app/saproutercertificate)
