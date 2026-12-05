# 文物修复保护档案系统

文物修复师、检测分析师和保护规划师共同管理可移动文物的检测评估、修复方案和预防性保护记录，核验修复效果后按年度汇总保护成果报告。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/TrainingFlowView.vue   标准学习签收与补考安排工作台
│   ├── src/data/modules.ts              30个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 文物登记 | `artifact_register` | 藏品档案 | 藏品编号、藏品名称、年代 |
| 病害评估 | `damage_assess` | 评估记录 | 关联藏品、病害类型、病害程度 |
| 材料分析 | `material_analysis` | 分析报告 | 分析样品、分析方法、成分结果 |
| 修复方案 | `restore_plan` | 方案文档 | 关联藏品、修复目标、修复工艺 |
| 修复实施 | `restore_process` | 实施记录 | 关联方案、操作步骤、使用材料 |
| 修复验收 | `restore_accept` | 验收记录 | 关联方案、验收项目、验收标准 |
| 环境监控 | `env_monitor` | 环境记录 | 监测区域、温度、湿度 |
| 虫霉防治 | `pest_control` | 防治记录 | 监测区域、虫害种类、霉变程度 |
| 展览筹划 | `exhibit_plan` | 展览项目 | 展览名称、展览主题、借展文物 |
| 外借管理 | `loan_out` | 借展档案 | 藏品编号、借用单位、借展项目 |
| 运输记录 | `transport_record` | 运输档案 | 运输任务、文物清单、运输方式 |
| 保险管理 | `insurance_policy` | 保单档案 | 关联文物、保险公司、保险金额 |
| 数字化项目 | `digitize_project` | 采集任务 | 关联藏品、采集方式、分辨率 |
| 技艺培训 | `skill_training` | 培训记录 | 培训主题、培训对象、培训讲师 |
| 学术成果 | `research_pub` | 研究成果 | 成果标题、研究领域、作者 |
| 年度报告 | `annual_report` | 保护年报 | 报告年份、保护项目、完成数量 |
| 设备校准 | `equipment_calib` | 计量档案 | 设备名称、设备型号、校准参数 |
| 标准管理 | `standard_reg` | 标准文献 | 标准编号、标准名称、发布机构 |
| 标准版本 | `standard_version` | 版本快照 | 快照编号、标准编号、版本、条款清单 |
| 标准勘误 | `standard_errata` | 标准勘误 | 勘误编号、原版本、新版本、受影响工艺、受影响条款 |
| 学习签收 | `standard_ack` | 学习签收单 | 签收单号、学习者、标准版本、确认条款、纸质签收状态 |
| 学习义务 | `learning_obligation` | 学习义务 | 义务编号、学习者、应学条款、已确认条款 |
| 送达记录 | `delivery_record` | 送达记录 | 送达单号、签收单号、送达渠道、送达状态 |
| 学员档案 | `learner_profile` | 学员档案 | 学习者、班组、原班组、所属工艺 |
| 考试场次 | `exam_session` | 考试场次 | 场次编号、场次类型、日期、容量、预留新考位 |
| 考试预约 | `exam_booking` | 考试预约 | 预约编号、学习者、场次编号、是否占位、排队序号 |
| 补考请求 | `makeup_request` | 补考请求 | 请求编号、学习者、允许场次、已选场次、安排场次 |
| 实践记录 | `practice_record` | 实践记录 | 实践编号、学习者、实践项目、核验结果 |
| 考核凭证 | `exam_credential` | 考核凭证 | 凭证编号、学习者、班组、考核项目 |
| 培训通知 | `training_notice` | 培训通知 | 通知编号、接收人、通知类型、关联场次 |

## 标准学习签收与补考安排

工作台「标准学习签收与补考」页面（`/training-flow`）与 `/api/workflow/*` 端点覆盖以下规则：

- **勘误逐人下发**：发布勘误后，按“受影响工艺 + 尚缺新版本学习证明”逐人下发学习签收，
  并为每张签收补一条逐人送达记录；重复发布只补登送达，不重复生成签收。
- **签收幂等**：同一签收重复提交只记一次抵用；只确认部分条款时保留未学义务，
  旧版本签收的重复提交不会冲销新版本义务。
- **补训名单**：只列原受影响工艺且尚缺新学习证明的学员，已确认者明确排除。
- **补考安排**：补考请求允许两场时默认继续占用原场；只有显式选择另一场才释放原场并转入专场，
  任何时刻同一学员最多一个有效占位。
- **原场释放**：释放考位时该场第一位等座学员自动转正并收到逐人通知。
- **回查**：已学条款与签发版本快照一起返回，旧考核凭证按签发时的原班组回查。
- **报名页**：`/api/workflow/registration/{learner}` 返回本周实际可考场次、原短场可领取状态、
  占位/等座与通知。

场景基准日默认为 `2026-12-05`，可用 `WORKBENCH_TODAY` 覆盖以回放验收；
`POST /api/workflow/demo/reset` 可把示例数据复位后重跑整条链路。

### 主要工作流端点

```text
POST /api/workflow/errata/{id}/publish
POST /api/workflow/acknowledgments/{id}/submit
POST /api/workflow/acknowledgments/{id}/paper
GET  /api/workflow/acknowledgments?learner=乙
GET  /api/workflow/makeup-candidates
POST /api/workflow/makeup-candidates/schedule
GET  /api/workflow/retest-content?learner=乙
POST /api/workflow/makeup-requests/{id}/arrange
POST /api/workflow/bookings/{id}/release
POST /api/workflow/waitlist
GET  /api/workflow/registration/{learner}
```

后端回归测试：`cd backend && .venv/bin/python -m unittest discover -s tests`。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
