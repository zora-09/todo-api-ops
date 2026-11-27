# todo-api 云服务器使用教程

适用环境：

- 生产节点：Rocky Linux 9，2核4G（运行 todo-api + PostgreSQL + 监控栈）
- 控制节点：Ubuntu 22.04，2核2G（运行 Ansible，通过 SSH 管理生产节点）
- 代码托管：GitHub（CI/CD 使用 GitHub Actions，GitLab 用户见第 6.5 节）

## 1. 架构与端口规划

```
开发者 --push--> GitHub --Actions SSH--> Rocky /opt/todo-api
                        |
Ubuntu 控制节点 --SSH/Ansible--> Rocky 192.168.x.x
                        |
运维人员 --SSH 隧道--> Rocky localhost:3000 (Grafana) / localhost:9090 (Prometheus)
```

| 端口 | 用途 | 开放范围 |
|------|------|----------|
| 22/tcp | SSH（Ansible + CI 部署通道） | 仅 Ubuntu 控制节点 IP + CI 出口 IP |
| 8080/tcp | todo-api 应用入口 | 仅受信网段（办公网/VPN），不要对 0.0.0.0/0 开放 |
| 9090/tcp | Prometheus Web | **不开安全组**，仅绑定 127.0.0.1，走 SSH 隧道 |
| 3000/tcp | Grafana Web | **不开安全组**，仅绑定 127.0.0.1，走 SSH 隧道 |
| 5432/tcp | PostgreSQL | **不开**，compose 未映射端口，仅容器内网可达 |

内存预算（4G 服务器）：app 256m + db 512m + prometheus 256m + grafana 128m ≈ 1.1G，剩余留给系统和缓存，比较宽裕。

## 2. 首次部署（Ansible，推荐）

### 2.1 Ubuntu 控制节点准备

```bash
# 安装 Ansible
sudo apt update && sudo apt install -y ansible

# 配置到 Rocky 的 SSH 免密（deploy 为 Rocky 上的部署账号）
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519 -N ""
ssh-copy-id deploy@<ROCKY_IP>
```

### 2.2 准备变量与 inventory

```bash
cd todo-api/ansible

# 1. 修改被控节点地址
vim inventory/hosts.ini          # 替换 ansible_host 和 ansible_user

# 2. 生成变量文件并填入强密码
cp group_vars/all.yml.example group_vars/all.yml
openssl rand -base64 24          # 生成两个密码分别填入 todo_db_password / grafana_admin_password

# 3. 加密变量文件（密码不再明文落盘）
ansible-vault encrypt group_vars/all.yml
```

### 2.3 Rocky 侧前置条件

- 已创建 `deploy` 用户并配置 sudo（`useradd deploy && passwd deploy && usermod -aG wheel deploy`）
- Rocky 可访问公网（首次部署 playbook 会自动安装 Docker CE 与 compose 插件）

### 2.4 执行部署

```bash
ansible-playbook deploy.yml --ask-vault-pass
```

playbook 做了这些事：添加 Docker CE 仓库并安装 → 启动 docker 服务 → 复制项目文件到 `/opt/todo-api` → 用 vault 变量渲染 `.env`（0600 权限）→ `docker compose up -d --build` → 循环验证 `/healthz` 返回 200。

### 2.5 部署验收

在 Rocky 上执行：

```bash
cd /opt/todo-api
docker compose ps                              # todo-app / todo-db 均为 running，todo-db 为 healthy

curl -i localhost:8080/healthz                 # HTTP/1.1 200 OK
curl localhost:8080/metrics | head            # http_requests_total / http_request_duration_seconds / app_build_info
curl localhost:8080/version                    # {"version":"1.0.0"}

# 故障演练：停库后 503，起库后恢复 200
docker compose stop db
curl -i localhost:8080/healthz                 # HTTP/1.1 503 Service Unavailable
docker compose start db && sleep 5
curl -i localhost:8080/healthz                 # HTTP/1.1 200 OK
```

## 3. 部署监控（Prometheus + Grafana）

### 3.1 新增文件说明

```
monitoring/
├── docker-compose.monitoring.yml   # 监控栈 overlay（prometheus + grafana 两个服务）
├── prometheus.yml                  # 抓取配置：job=todo-api，目标 app:8000
├── alerts.yml                      # 告警规则（4 条，见 3.4）
└── grafana/
    ├── provisioning/
    │   ├── datasources/prometheus.yml  # 自动注入 Prometheus 数据源
    │   └── dashboards/dashboards.yml   # 自动加载看板
    └── dashboards/todo-api-dashboard.json  # todo-api 专用看板（8 个面板）
```

`.env` 中新增了 `GRAFANA_ADMIN_PASSWORD`（Ansible 部署时从 vault 自动渲染）。

### 3.2 启动监控栈

在 Rocky 的项目根目录执行（overlay 必须与主 compose 一起 `-f`，网络才互通）：

```bash
cd /opt/todo-api
docker compose -f docker-compose.yml -f monitoring/docker-compose.monitoring.yml up -d
docker compose -f docker-compose.yml -f monitoring/docker-compose.monitoring.yml ps
```

之后日常启停管理栈都使用这条带两个 `-f` 的命令。

### 3.3 通过 SSH 隧道访问（不开放安全组端口）

在本地电脑执行：

```bash
ssh -N -L 9090:127.0.0.1:9090 -L 3000:127.0.0.1:3000 deploy@<ROCKY_IP>
```

然后浏览器访问：

- Grafana：http://localhost:3000，账号 `admin`，密码为 `.env` 中的 `GRAFANA_ADMIN_PASSWORD`
- Prometheus：http://localhost:9090

看板不需要手工导入：Grafana provisioning 会自动加载 `todo-api` 看板（数据源 + 看板全自动）。

### 3.4 看板与告警内容

看板面板：

| 面板 | PromQL |
|------|--------|
| 服务状态 | `up{job="todo-api"}` |
| 当前版本 | `count by (version) (app_build_info)` |
| 总 QPS | `sum(rate(http_requests_total[5m]))` |
| 5xx 比例 | `sum(rate(http_requests_total{status=~"5.."}[5m])) / clamp_min(sum(rate(http_requests_total[5m])), 0.001)` |
| 各路由 QPS | `sum by (path) (rate(http_requests_total[5m]))` |
| P95 耗时 | `histogram_quantile(0.95, sum by (le, path) (rate(http_request_duration_seconds_bucket[5m])))` |
| 状态码分布 | `sum by (status) (rate(http_requests_total[5m]))` |
| 应用内存 | `process_resident_memory_bytes{job="todo-api"}` |

告警规则（Prometheus UI → http://localhost:9090/alerts 查看）：

| 告警 | 触发条件 | 级别 |
|------|----------|------|
| TodoApiMetricsDown | 抓不到 /metrics 持续 1 分钟 | critical |
| TodoApiHealthz503 | /healthz 出现过 503 | critical |
| TodoApiHigh5xxRate | 5xx 占比 > 5% 持续 5 分钟 | warning |
| TodoApiLatencyHigh | P95 > 1s 持续 10 分钟 | warning |

### 3.5 监控验收

```bash
# Prometheus 已抓到数据
curl http://127.0.0.1:9090/api/v1/query?query=up | grep todo-api

# 触发 healthz 告警：停库等 15s，Prometheus /alerts 页面应变红
docker compose stop db
sleep 20
docker compose start db
```

通知渠道（邮件/钉钉/飞书）需接入 Alertmanager 后再接到 webhook，属于下一步扩展，见第 8 节清单。

## 4. CI/CD（GitHub Actions）

### 4.1 Rocky 侧一次性准备

```bash
# 1. 生成只读 deploy key，公钥添加到 GitHub 仓库 Settings → Deploy keys（只勾只读）
ssh-keygen -t ed25519 -f ~/.ssh/deploy_key -N ""

# 2. 用 deploy key 克隆仓库到部署目录
cat >> ~/.ssh/config <<'EOF'
Host github.com
  IdentityFile ~/.ssh/deploy_key
EOF
git clone git@github.com:<你的用户名>/todo-api.git /opt/todo-api

# 3. 若此前用 Ansible 部署过，/opt/todo-api 已存在，改为：
cd /opt/todo-api
git remote set-url origin git@github.com:<你的用户名>/todo-api.git
```

`.env` 不在 git 中，保持现状即可（Ansible 已渲染好，CI 不会覆盖它）。

### 4.2 GitHub 侧配置

仓库 Settings → Secrets and variables → Actions 添加：

| Secret | 值 |
|--------|----|
| `ROCKY_HOST` | Rocky 公网/内网 IP |
| `ROCKY_USER` | `deploy`（须在 docker 组内） |
| `ROCKY_SSH_KEY` | 能登录 Rocky 的私钥全文 |

### 4.3 工作流行为（.github/workflows/ci-cd.yml）

```
push 到任意分支 / PR → test 作业：依赖安装 → 语法检查 → 构建镜像 → 起完整栈冒烟测试 /healthz 与 /version
push 到 main / 打 v* tag → deploy 作业：SSH 到 Rocky → git checkout 本次 commit → compose up -d --build → 健康检查
```

日常发布流程：

```bash
git commit -m "feat: xxx"
git push origin main          # 直接部署到生产
# 或走版本化发布：
git tag v1.0.1 && git push origin v1.0.1   # 部署并把 APP_VERSION 写为 v1.0.1
```

tag 发布时会自动 `sed` 更新服务器 `.env` 里的 `APP_VERSION`，镜像 tag 随之变化，`/version` 端点与 Grafana 版本面板同步更新。

### 4.4 回滚

```bash
# 在 Rocky 上回退到上一个 tag
ssh deploy@<ROCKY_IP>
cd /opt/todo-api
git fetch --all --tags
git checkout --force v1.0.0
sed -i "s/^APP_VERSION=.*/APP_VERSION=v1.0.0/" .env
docker compose up -d --build
```

### 4.5 GitLab CI 等价写法

`.gitlab-ci.yml` 的对应结构：`test` 阶段用 `image: python:3.12-slim` 跑 `compileall` + docker build；`deploy` 阶段在 runner 上执行 `ssh deploy@$ROCKY_HOST "cd /opt/todo-api && git fetch && git checkout $CI_COMMIT_SHA && docker compose up -d --build"`，私钥放 GitLab CI Variables（File 类型）。核心逻辑与 GitHub Actions 版完全一致。

### 4.6 与 Ansible 的分工

- Ansible：首次初始化、批量变更基础设施（装 Docker、改防火墙、全量同步文件）
- CI/CD：日常代码发布（增量、高频、自动验证）

两者可以合并：在 GitHub Actions 里调用 `ansible-playbook`（把 vault 密码放 Secrets），本文档推荐上面的轻量 SSH 方案，链路更短、排错更直接。

## 5. 日常运维

### 5.1 日志

应用只输出 stdout/stderr，由 docker json-file 驱动收集并自动轮转（10MB × 3 份）：

```bash
docker compose logs -f --tail 100 app     # 实时跟踪
docker compose logs db | tail -50         # 数据库日志
```

### 5.2 数据库备份与恢复

```bash
# 手工备份（人为操作允许 compose exec；Ansible 剧本中禁用 exec）
docker compose exec -T db pg_dump -U todo_user todo | gzip > todo-$(date +%F).sql.gz

# 恢复
gunzip -c todo-2026-11-21.sql.gz | docker compose exec -T db psql -U todo_user -d todo

# 定时备份（crontab -e，每天 3 点，保留 7 天）
0 3 * * * cd /opt/todo-api && docker compose exec -T db pg_dump -U todo_user todo | gzip > /var/backups/todo-$(date +\%F).sql.gz && find /var/backups -name 'todo-*.sql.gz' -mtime +7 -delete
```

### 5.3 常见故障排查

| 现象 | 排查顺序 |
|------|----------|
| `/healthz` 503 | `docker compose ps`（db 是否 healthy）→ `docker compose logs db` → 密码是否与 .env 一致 |
| app 容器反复重启 | `docker inspect todo-app --format '{{.State.OOMKilled}}'`（OOM 则调大 mem_limit）→ `docker compose logs app` |
| Prometheus 无数据 | `curl http://127.0.0.1:8080/metrics`（应用侧）→ prometheus targets 页面看抓取报错 |
| Grafana 看板空 | 数据源 provisioning 是否加载（Grafana 日志）→ 隧道是否还连着 |
| CI 部署失败 | Actions 日志 → Rocky 上 `git fetch` 权限（deploy key）→ 8080 是否被占用 |

## 6. 生产环境必须修改清单

1. `.env` / vault：`POSTGRES_PASSWORD`、`GRAFANA_ADMIN_PASSWORD` 使用强密码
2. 安全组：8080 限受信网段；22 限 Ansible 节点 + CI 出口 IP；9090/3000 保持不开
3. `ansible.cfg`：首次部署后把 `host_key_checking` 改回 `True`
4. SSH：禁用密码登录（`PasswordAuthentication no`）
5. 镜像仓库：把基础镜像和业务镜像推到私有 registry，compose 中 `image:` 改为 registry 地址
6. 数据：pgdata 目前只有本地卷，接入定时备份（5.2 节）并演练恢复；有条件加异地副本
7. 通知：接入 Alertmanager + 邮件/钉钉/飞书 webhook，让告警真正送达
8. 版本流水线：APP_VERSION 由 git tag 驱动（CI 已实现），禁止手工改 `.env`
9. 表结构演进：引入 Alembic 迁移，替代 `create_all`
10. TLS：对外提供正式域名时前置 nginx/caddy 做 HTTPS，8080 继续只对反代开放

## 7. 扩展方向

- 接入 Alertmanager 实现告警通知
- `docker compose logs` 换 Loki + Promtail，集中检索
- 用 cAdvisor 容器采集 db/prometheus 自身资源指标
- Ansible 增加 `firewalld` 模块任务，把端口策略也代码化
