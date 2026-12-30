# 0011 单工作区构建与装配边界

六个描述符独立解析。路径按目录段最长匹配，具体归属以 [units.json](../../build/units/units.json) 为准。版本来源为拟定的版本清单键，入口与逻辑表名是设计登记，尚未构建或建表。

| 单元 | 产物 | 维护人 |
|---|---|---|
| platform-contracts | hh-contracts | 契约维护人 |
| platform-framework | hh-framework | 框架维护人 |
| platform-server | hh-server | 宿主维护人 |
| platform-ui | hh-ui | 前端维护人 |
| platform-governance | hh-checks | 治理负责人 |
| platform-release | hh-release-lib、release-web | 发布负责人 |

依赖图按生产者指向消费者排列。

```text
contracts → framework → release 库 → server
contracts → release 库、server、ui
framework → server
server + ui + release-web + governance → 发行汇总
```

发布治理库不依赖宿主或待生成的发行锁。仅 platform/runtime/boot/ 装配后端。V0.1 验宿主与迁移，V0.2 接入 IAM，V0.9 接入发布库，V1.0 验完整装配。模块缺席时关闭关联入口。COMMON 合并 file 和 message 的管理界面，写权仍分开。IAM 三中心分别写应用、身份、成员数据。open 只授予能力，机器身份归 iam。ops 投递事件，消息内容归 message。应用端只经同源 BFF 访问。

F04 落实唯一启动工程，F12 复核逐域迁移与依赖，U03 核对入口隔离，D07 复核锁与产物。拆分前先锁定端口、事件和幂等语义，验新旧适配器，再转移唯一写权。回退须同时核对数据库兼容性。本卡没有公共接口或迁移变更。

运行 `python -B engineering/checks/F11/check.py`。缺负责人、同表多写、环依赖、共享检查库反向引用宿主均应拒绝。
