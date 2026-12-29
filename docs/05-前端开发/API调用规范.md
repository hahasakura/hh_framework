# API调用规范

## 会话和传输

统一入口为 U06 session.ts 与后续 R04 发布包装，F05 仅探针适配。按[API 契约](../03-系统架构/API接口契约.md)的 operationId、DTO 和头生成窄服务函数，禁止页面直接 fetch，禁止将 bearer 或客户端机密交浏览器。GET 受保护查询不持久缓存，写意图持有固定键和版本，切换上下文后不得重提。401 只登录一次，403 清空，409 重读，429 显示重试时间，503 核对原键。

~~~ts
type Call<T> = {signal:AbortSignal, contextRef:string, seq:number, input:T}
type Result<T> = {ok:true, data:T, request_id:string} |
  {ok:false, code:string, message:string, request_id:string, retryable:boolean}
~~~

Result 是 SDK 内部判别联合，HTTP 成功体是操作声明中的字段。将 URL、日期、服务器时区、snake_case 和缺省字段集中映射。下载按受限引用获取流。跨页只传资源 ID，详情重验。

## V3.3.3 开发与验收约束

DEV-01 前端必填字段注明来源与加载失败处理。DEV-02 跨域状态注明所有者及版本。DEV-03 批量按业务键拒绝重复和冲突。DEV-04 扩权先预览影响再由服务端重验。DEV-05 恢复资源禁止恢复旧授权。DEV-06 关联规则及测试变化重验。DEV-07 专项逐条留存独立证据。

见[冻结修订](../03-系统架构/V3.3.3架构冻结修订.md)。

## V3.3.4 冻结前一致性修订

[修订与场景表](../03-系统架构/V3.3.4冻结前一致性修订.md)规定 DEV-08 全部接口样例须符合契约、DEV-09 跨字段及预览差量语义校验、DEV-10 按场景编号验证上游证据及发行锁。F09、P06 同步加载授权专题。任务定义绑定对应开发规范、页面与组件正文。仍待冻结评审。
