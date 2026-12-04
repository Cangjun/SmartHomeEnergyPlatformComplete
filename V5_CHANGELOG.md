# v5 相对 v4 改动清单

对比基准：`SmartHomeEnergyPlatformComplete_v4` → `SmartHomeEnergyPlatformComplete_v5`

说明：有实质代码改动的文件共 7 个。`README.md` / `CHANGELOG.md` 已同步为 v5；ER 图见 `docs/ER.md`。嵌套重复目录已删除。

---

## 有改动的文件

| 文件 | 变化性质 |
|------|----------|
| `app.py` | 注册接口、管理员权限收紧、场景详情 API、设备类型去重 |
| `budgets.py` | 预算按指定月份查询 |
| `schema.py` | DB 版本 3→5，新增迁移 |
| `sql/01_schema.sql` | 设备类型唯一约束、设备名长度约束 |
| `static/index.html` | 注册表单 UI |
| `static/app.js` | 注册流程 + 管理端筛选/交互 |
| `verify_project.py` | 回归测试对齐新行为 |

---

## A. 新功能

- [x] 居民自助注册：`POST /api/register`
  - 校验 11 位手机号、密码 6–72 位、可选邮箱
  - 角色固定 `RESIDENT`，并写入默认通知偏好
- [x] 登录页「Create an account」表单（管理员登录时隐藏）
- [x] 管理端场景详情接口：`GET /api/admin/scenes`（含 actions、创建者、家庭列表）
- [x] 注册相关回归：`check_register`

## B. 账单 / 预算

- [x] `/api/bills` 的 `budget` 跟随所选账单月（不再总是当前月）
- [x] `can_set_budget`：仅 **OWNER 且查看当月** 为 `true`
- [x] `budget_view(home, month=None)` 支持历史月用量；未来月直接报错

## C. 管理员权限收紧

| 操作 | v4 | v5 |
|------|----|----|
| 改房屋名/地址 | 允许 PUT | **403 禁止** |
| 删除设备 | 有条件可删 | **一律 403**（只能 Disable） |
| 改设备 ON/OFF status | 可改 | **403 禁止** |
| 设备跨家庭挪房间 | 返回 409 | **403**，并校验同 home |
| 设备类型同名不同功率 | 不允许（`type_name` UNIQUE） | **允许**，唯一键改为 `(type_name, rated_power_w)` |

## D. 数据库

- [x] `schema.VERSION`：`3` → `5`
- [x] 迁移到 v4：补跑 `sql/07_device_name.sql`
- [x] 迁移到 v5：重建 `device_types`，唯一约束改为「类型名 + 额定功率」
- [x] `01_schema.sql`：`device_name` 增加 `length(trim(...)) BETWEEN 1 AND 120`
- [x] `01_schema.sql`：`device_types` 去掉单列 UNIQUE，改为 `UNIQUE(type_name, rated_power_w)`

## E. 管理端 UI

- [x] **Users**：按姓名 / 手机 / 状态 / 角色筛选
- [x] **Homes**：去掉 Edit，只保留删除空房 + 名称/地址筛选
- [x] **Devices**：家庭 → 房间级联筛选；新增时先选类型名再选额定功率
- [x] **Device types**：按名称分组展示多功率档 + 名称/功率筛选
- [x] **Scenes**：名称 / 家庭 / 发布状态筛选，展开查看 device actions
- [x] 设备编辑去掉 status 下拉与 Delete 按钮

---

## 未改动的主要文件（与 v4 一致）

`automation.py`、`billing.py`、`database.py`、`energy.py`、`generator.py`、`operations.py`、`setup.py`、`.gitignore`、`README.md`、`CHANGELOG.md`、`sql/02`–`07`、`prototype/register.html`
