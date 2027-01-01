// 反例五：标准页面引入额外 UI 库 @mui/material。
import React from 'react';
import { Button } from '@mui/material';

export function ExtraUiLibraryButton() {
  return <Button variant="contained">额外 UI 库</Button>;
}
