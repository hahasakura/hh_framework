import {
  createContext,
  useContext,
  useLayoutEffect,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react'
import { App as AntApp, ConfigProvider, Drawer, Button, Radio, Switch, Tooltip } from 'antd'
import { CheckOutlined, ReloadOutlined } from '@ant-design/icons'
import zhCN from 'antd/locale/zh_CN'
import { defaults, visualValues, makeTheme, families, brandTones, type Appearance } from './theme'
import { size } from './design/theme'
import { SiteMark } from './components/SiteMark'
import sites from './config/sites.json'

const KEY = 'hh.shared.appearance.v1'
function loadAppearance() {
  try {
    const v = JSON.parse(localStorage.getItem(KEY) || 'null')
    if (
      v &&
      Object.hasOwn(families, v.family) &&
      [13, 14, 16, 18].includes(v.size) &&
      /^#[0-9a-f]{6}$/i.test(v.accent) &&
      (!v.ink || /^#[0-9a-f]{6}$/i.test(v.ink)) &&
      typeof v.dark === 'boolean' &&
      (v.brandTone === undefined || brandTones.includes(v.brandTone)) &&
      (v.motion === undefined || ['normal', 'slow', 'off'].includes(v.motion))
    )
      return {
        ...defaults,
        ...v,
        brandTone: v.brandTone ?? defaults.brandTone,
        motion: v.motion ?? defaults.motion,
      } as Appearance
    return { ...defaults, dark: localStorage.getItem('hh-iam-theme') === 'dark' }
  } catch {
    return defaults
  }
}
// 解析后的标志配色：auto 按当前界面明暗取标准（浅色）或深色底版，mono 继承 currentColor
type ResolvedBrandTone = 'light' | 'dark' | 'mono'
type Controls = {
  dark: boolean
  brandTone: ResolvedBrandTone
  toggleDark: () => void
  openSettings: () => void
}
const ThemeModeContext = createContext<Controls | null>(null)
export function useThemeMode() {
  const ctx = useContext(ThemeModeContext)
  if (!ctx) throw Error('缺少主题提供方')
  return ctx
}
function Swatches({
  label,
  value,
  colors,
  change,
}: {
  label: string
  value: string
  colors: string[][]
  change: (v: string) => void
}) {
  return (
    <div className="ui-field">
      <div>
        {label}
        <small>{value.toUpperCase() || '跟随明暗'}</small>
      </div>
      <div className="color-options">
        {colors.map(([color, name]) => (
          <Tooltip title={name} key={color}>
            <button
              type="button"
              aria-label={label + ' · ' + name}
              aria-pressed={value === color}
              onClick={() => change(color)}
              style={{ background: color || 'linear-gradient(135deg,#262626 50%,#eee 50%)' }}
            >
              {color === value && <CheckOutlined />}
            </button>
          </Tooltip>
        ))}
        <label className="custom-color">
          自选
          <input
            aria-label={'自选' + label}
            type="color"
            value={value || '#262626'}
            onChange={(e) => change(e.target.value)}
          />
        </label>
      </div>
    </div>
  )
}
export function ThemeModeProvider({ children }: { children: ReactNode }) {
  const [ui, apply] = useState(loadAppearance)
  const [shown, show] = useState(false)
  const [stored, store] = useState(true)
  const theme = useMemo(() => makeTheme(ui), [ui])
  function change(p: Partial<Appearance>) {
    const v = { ...ui, ...p }
    apply(v)
    try {
      localStorage.setItem(KEY, JSON.stringify(v))
      store(true)
    } catch {
      store(false)
    }
  }
  const toggleDark = () =>
    change(
      ui.dark
        ? { dark: false, darkInk: ui.ink, ink: ui.lightInk || '' }
        : { dark: true, lightInk: ui.ink, ink: ui.darkInk || '' },
    )
  useEffect(() => {
    function sync() {
      apply(loadAppearance())
    }
    function receive(e: StorageEvent) {
      if (e.key === KEY) sync()
    }
    window.addEventListener('storage', receive)
    window.addEventListener('pageshow', sync)
    return () => {
      window.removeEventListener('storage', receive)
      window.removeEventListener('pageshow', sync)
    }
  }, [])
  useLayoutEffect(() => {
    const root = document.documentElement
    const v = visualValues(ui)
    root.classList.toggle('dark-mode', ui.dark)
    root.style.colorScheme = ui.dark ? 'dark' : 'light'
    if (ui.motion === 'normal') delete root.dataset.motion
    else root.dataset.motion = ui.motion
    for (const [name, value] of Object.entries({
      'font-sans': v.family,
      'type-scale': String(ui.size / 14),
      'base-size': ui.size + 'px',
      brand: v.primary,
      link: v.link,
      'hover-link': v.linkHover,
      ink: v.text,
      secondary: v.secondary,
      muted: v.muted,
      highlight: v.highlight,
      // 间距 token 的唯一来源是 design/theme.ts，styles.css 里的 :root 值仅作首屏回退
      gap: size.gap + 'px',
      'page-pad-y': size.pagePadY,
      'page-pad-x': size.pagePadX,
    }))
      root.style.setProperty('--' + name, value)
  }, [ui])
  const resolvedBrandTone: ResolvedBrandTone =
    ui.brandTone === 'auto' ? (ui.dark ? 'dark' : 'light') : ui.brandTone
  return (
    <ThemeModeContext.Provider
      value={{
        dark: ui.dark,
        brandTone: resolvedBrandTone,
        toggleDark,
        openSettings: () => show(true),
      }}
    >
      <ConfigProvider locale={zhCN} theme={theme}>
        <AntApp>
          {children}
          <Drawer
            open={shown}
            onClose={() => show(false)}
            title="UI 设置"
            size={392}
            footer={
              <div className="ui-footer">
                <Button aria-label="恢复默认" icon={<ReloadOutlined />} onClick={() => change(defaults)}>
                  恢复默认
                </Button>
                <Button type="primary" autoInsertSpace={false} onClick={() => show(false)}>
                  完成
                </Button>
              </div>
            }
          >
            <div className="ui-options">
              <div className="ui-sample">
                <small>预览 · HH Framework</small>
                <h3>统一身份认证平台</h3>
                <div className="ui-site-marks">
                  {(Object.keys(sites) as Array<keyof typeof sites>).map((site) => (
                    <Tooltip key={site} title={sites[site].title}>
                      <span role="img" aria-label={sites[site].title}>
                        <SiteMark site={site} tone={resolvedBrandTone} />
                      </span>
                    </Tooltip>
                  ))}
                </div>
                <span>用户访问量 12,568</span>
                <span className="theme-chip">已启用</span>
              </div>
              <div className="ui-field">
                <div>
                  界面模式
                  <Switch
                    checked={ui.dark}
                    checkedChildren="深色"
                    unCheckedChildren="浅色"
                    onChange={toggleDark}
                  />
                </div>
              </div>
              <div className="ui-field">
                <div>
                  品牌标志
                  <small>
                    {ui.brandTone === 'auto'
                      ? ui.dark
                        ? '跟随明暗 · 深色底版'
                        : '跟随明暗 · 标准版'
                      : ui.brandTone === 'mono'
                        ? '单色 · 继承文字色'
                        : ui.brandTone === 'dark'
                          ? '深色底版'
                          : '浅色标准版'}
                  </small>
                </div>
                <Radio.Group
                  block
                  optionType="button"
                  value={ui.brandTone}
                  onChange={(e) => change({ brandTone: e.target.value })}
                  options={[
                    { label: '自动', value: 'auto' },
                    { label: '浅色', value: 'light' },
                    { label: '深色', value: 'dark' },
                    { label: '单色', value: 'mono' },
                  ]}
                />
              </div>
              <div className="ui-field">
                <div>
                  加载动效
                  <small>
                    {ui.motion === 'normal'
                      ? '0.75s 匀速'
                      : ui.motion === 'slow'
                        ? '1.6s 降速'
                        : '完全静止'}
                  </small>
                </div>
                <Radio.Group
                  block
                  optionType="button"
                  value={ui.motion}
                  onChange={(e) => change({ motion: e.target.value })}
                  options={[
                    { label: '正常', value: 'normal' },
                    { label: '降速', value: 'slow' },
                    { label: '静止', value: 'off' },
                  ]}
                />
              </div>
              <div className="ui-field">
                <div>字体</div>
                <div className="font-options">
                  {(Object.keys(families) as (keyof typeof families)[]).map((family) => (
                    <Button
                      key={family}
                      aria-pressed={ui.family === family}
                      type={ui.family === family ? 'primary' : 'default'}
                      style={{ fontFamily: families[family] }}
                      onClick={() => change({ family })}
                    >
                      {family}
                    </Button>
                  ))}
                </div>
              </div>
              <div className="ui-field">
                <div>
                  字号<small>基准字号 {ui.size} px</small>
                </div>
                <Radio.Group
                  block
                  optionType="button"
                  value={ui.size}
                  onChange={(e) => change({ size: e.target.value })}
                  options={[13, 14, 16, 18].map((value) => ({ label: value + ' px', value }))}
                />
              </div>
              <Swatches
                label="字体颜色"
                value={ui.ink}
                colors={
                  ui.dark
                    ? [
                        ['', '自动'],
                        ['#ffffff', '白色'],
                        ['#cdddf5', '雾蓝'],
                        ['#c8eadb', '浅绿'],
                        ['#ffe6b8', '暖白'],
                      ]
                    : [
                        ['', '自动'],
                        ['#151515', '墨黑'],
                        ['#234268', '藏蓝'],
                        ['#16574c', '青黛'],
                        ['#634431', '棕褐'],
                      ]
                }
                change={(ink) => change({ ink })}
              />
              <Swatches
                label="主题色"
                value={ui.accent}
                colors={[
                  ['#245be7', '设计蓝'],
                  ['#1677ff', '科技蓝'],
                  ['#088478', '青绿'],
                  ['#6751cf', '紫罗兰'],
                  ['#d46b08', '琥珀橙'],
                  ['#cf3867', '玫红'],
                ]}
                change={(accent) => change({ accent })}
              />
              <small>
                {stored
                  ? '所选样式即时生效，各站点共享。浅色和深色模式分别记住字体颜色。'
                  : '当前浏览器限制存储，设置仅在本页生效。'}
              </small>
            </div>
          </Drawer>
        </AntApp>
      </ConfigProvider>
    </ThemeModeContext.Provider>
  )
}
