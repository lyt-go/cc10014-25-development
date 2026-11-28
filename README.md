# 古建筑修缮管理平台

文保工程师、工匠和监理共同管理古建筑修缮工序，审核修缮方案，签收变更后按确认版施工。

这是一个前后端分离的管理平台：前端 Vue 3 + Vite + TypeScript，后端 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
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
| 建筑勘查 | `building_survey` | 勘查记录 | 建筑名称、勘查部位、病害类型 |
| 修缮方案 | `restoration_plan` | 修缮方案 | 方案编号、对应勘查、修缮工艺 |
| 材料核验 | `material_verify` | 材料核验单 | 材料名称、规格型号、供应商 |
| 工匠分配 | `craftsman_assign` | 工匠分配单 | 工匠姓名、技艺类别、资质等级 |
| 工序编排 | `work_sequence` | 工序卡 | 工序名称、前置工序、所需工匠 |
| 质量检查 | `quality_inspect` | 检查记录 | 检查工序、检查项目、技术标准 |
| 历史图纸 | `historical_drawing` | 历史图纸 | 图纸编号、绘制年代、绘制内容 |
| 构件登记 | `component_registry` | 构件档案 | 构件名称、所属建筑、材质类型 |
| 环境监测 | `env_monitor` | 监测数据 | 监测位置、温度读数、湿度读数 |
| 修缮日志 | `restoration_log` | 施工日志 | 施工日期、对应工序、施工内容 |
| 验收记录 | `acceptance_record` | 验收报告 | 验收工序、验收标准、验收结论 |
| 修缮支出 | `funding_use` | 支出记录 | 支出项目、支出类别、预算金额 |
| 档案归档 | `archive_mgmt` | 修缮档案 | 档案名称、档案类别、形成日期 |
| 专家评审 | `expert_review` | 评审意见 | 评审方案、专家姓名、专业领域 |
| 安全交底 | `safety_briefing` | 交底记录 | 交底工序、危险源、防护措施 |
| 施工排期 | `construction_schedule` | 排期计划 | 计划工序、开始日期、结束日期 |
| 变更签证 | `change_order` | 变更签证单 | 变更事项、变更原因、影响工序 |
| 竣工总结 | `completion_summary` | 竣工报告 | 修缮项目、开工日期、竣工日期 |

## 竣工备案缺件 / 补件工作台

竣工总结原来只有报告自身的状态流转，档案员看不到「这份报告还差哪些附件」。
现在备案以**报告要求的附件是否齐全**为准，并配套一个按报告查缺件、发起补件的工作台。

- 前端：`/completion-filing`（侧栏「备案缺件工作台」，或在竣工总结页点「备案缺件工作台」）。
- 后端：`app/services/filing.py` 承载附件要求、补件单、备案回执三张内部工作表，
  `app/routers/completion_filing.py` 提供固定路径接口。

### 规则

- 报告要求的附件：验收报告（按报告 `关联验收` 逐份）、施工日志、竣工图，共三份必备附件。
- **只按锚点核销**：每份附件要求带 `来源模块:来源记录` 锚点（如 `completion_summary:2:竣工图`、
  `acceptance_record:1`）。档案归档入库时只核销锚点匹配的那一条缺件，同名的另一期报告
  不会互相顶替；一份档案只核销一条缺件。
- **转交不改单**：待补件可转交给其他档案员；转交后重复提交已归档附件，只核销原来那条缺件。
- **备案回执是快照**：`执行备案` 取一次附件要求快照生成 `BA-xxxx` 回执，记录本次核对了哪些
  档案、哪些还需要补。备案在途遇到迟到附件时，回执保持快照口径，入库结果只同步到报告的
  「备案待办」；未被本次备案采纳的补件单仍留在补件列表，档案员可以继续完成。
- 附件齐全时报告转为 `已备案`；缺件时转为 `待补充` 并自动签发补件单。

### 接口

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/completion-filing/shortages/{report_id}` | 按报告查缺件（工作台数据） |
| GET | `/api/completion-filing/receipts/{report_id}` | 备案回执（含核对档案、缺件） |
| GET | `/api/completion-filing/supplements?report_id=&status=&archive_staff=` | 补件列表 |
| POST | `/api/completion-filing/supplements/{ticket_no}/transfer` | 转交补件单 |
| POST | `/api/completion-filing/supplements/{ticket_no}/submit` | 提交补件（归档入库） |
| POST | `/api/completion_summary/{id}/actions` | `执行备案` / `发起补件` / `转交补件` |

### 示例数据

竣工报告 `#2` 的三份必备附件里，验收报告与施工日志已入库（档案 `#4`、`#5`），
竣工图未入库。测试 `tests/test_completion_filing.py` 用它模拟「提交第三份与执行备案相遇」：
先并发提交竣工图与执行备案，再检查备案回执与补件列表里第三份的去向。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 每个模块仍保留独立`backend/app/services/<模块>.py`；纯前端保留
  `frontend/src/domain/<模块>.ts`，用于承载真实业务差异并维持36题位容量。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

领域：应用开发
子方向：web前端/全栈开发
