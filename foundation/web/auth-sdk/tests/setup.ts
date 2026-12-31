import { afterEach } from 'vitest';

// 每个用例后清理浏览器存储，保证用例之间互不影响
afterEach(() => {
  window.localStorage.clear();
  window.sessionStorage.clear();
});
