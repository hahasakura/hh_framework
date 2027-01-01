import React from 'react';
import { createRoot } from 'react-dom/client';
import VersionManagementApp from './HHVersionCompare';

const container = document.getElementById('root');
if (!container) {
  throw new Error('missing #root');
}
createRoot(container).render(<VersionManagementApp />);
