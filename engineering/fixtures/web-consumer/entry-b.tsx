// 接入方 B 最小入口：只导入发布包，使用 B 自己的公开配置与紫色主题。
import { mountConsumer } from '@hh/web-platform-sdk';

mountConsumer({
  consumerId: 'B',
  entryId: 'webB',
  poolId: 'P',
  allowedIssuerOrigins: ['https://id-b.example.invalid'],
  extendedLogoutEnabled: true,
  themeBrand: 'hh-purple',
  title: '接入方 A 与 B',
});
