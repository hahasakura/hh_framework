// 接入方 A 最小入口：只导入发布包，使用 A 自己的公开配置与默认主题。
import { mountConsumer } from '@hh/web-platform-sdk';

mountConsumer({
  consumerId: 'A',
  entryId: 'webA',
  poolId: 'P',
  allowedIssuerOrigins: ['https://id-a.example.invalid'],
  extendedLogoutEnabled: true,
  themeBrand: 'hh-default',
  title: '接入方 A 与 B',
});
