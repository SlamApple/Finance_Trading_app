import {
  Button,
  Content,
  Header,
  HeaderGlobalAction,
  HeaderGlobalBar,
  HeaderMenuButton,
  HeaderName,
  InlineNotification,
  PasswordInput,
  SideNav,
  SideNavItems,
  SideNavLink,
  SkipToContent,
  Tag,
  Theme,
} from '@carbon/react';
import { Asleep, Light, Logout } from '@carbon/icons-react';
import { useCallback, useEffect, useState } from 'react';
import { api, ApiError, canAct, clearToken, setToken, type Role } from './api';
import { Disclaimer, DISCLAIMER_TEXT, ToastHost, WorkerBanner, type ToastItem } from './components';
import { useWorker } from './hooks';
import { Audit } from './pages/Audit';
import { Backtests } from './pages/Backtests';
import { Costs } from './pages/Costs';
import { DailyBooks } from './pages/DailyBooks';
import { Demo } from './pages/Demo';
import { Overview } from './pages/Overview';
import { PositionsOrders } from './pages/PositionsOrders';
import { Profiles } from './pages/Profiles';
import { Scanner } from './pages/Scanner';
import { Settings } from './pages/Settings';
import { Simulation } from './pages/Simulation';
import { Transactions } from './pages/Transactions';
import { RoleContext, ToastContext, WorkerContext, type Notify } from './session';

export const PAGES = [
  { id: 'overview', label: 'Overview', view: Overview },
  { id: 'settings', label: 'Settings', view: Settings },
  { id: 'scanner', label: 'Scanner', view: Scanner },
  { id: 'simulation', label: 'Simulation', view: Simulation },
  { id: 'demo', label: 'Demo day', view: Demo },
  { id: 'positions', label: 'Positions & orders', view: PositionsOrders },
  { id: 'transactions', label: 'Transactions', view: Transactions },
  { id: 'books', label: 'Daily books', view: DailyBooks },
  { id: 'profiles', label: 'Risk profiles', view: Profiles },
  { id: 'backtests', label: 'Backtests & gate', view: Backtests },
  { id: 'costs', label: 'Cost calculator', view: Costs },
  { id: 'audit', label: 'Audit log', view: Audit },
] as const;

const NARROW = '(max-width: 1055px)';
const THEME_KEY = 'tp_theme';
const TOAST_MS = 6000;

function useNarrow(): boolean {
  const [narrow, setNarrow] = useState(() => window.matchMedia?.(NARROW).matches ?? false);
  useEffect(() => {
    const mq = window.matchMedia?.(NARROW);
    if (!mq) return;
    const onChange = () => setNarrow(mq.matches);
    mq.addEventListener('change', onChange);
    return () => mq.removeEventListener('change', onChange);
  }, []);
  return narrow;
}

function Login({ onLogin, message }: { onLogin: (role: Role) => void; message: string | null }) {
  const [token, setTokenInput] = useState('');
  const [error, setError] = useState<string | null>(message);

  const submit = async () => {
    setToken(token);
    try {
      const me = await api.get<{ role: Role }>('/api/me');
      onLogin(me.role);
    } catch (e) {
      clearToken();
      setError(e instanceof ApiError && e.status === 401 ? 'Invalid token.' : 'Backend not reachable.');
    }
  };

  return (
    <div className="login-page">
      <form
        className="login"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <div className="login-brand">IBM</div>
        <h2>Trading Platform</h2>
        <p>Enter your API token. It is kept for this browser tab only.</p>
        <PasswordInput id="token" labelText="API token" value={token} onChange={(e) => setTokenInput(e.target.value)} autoComplete="off" />
        {error && <InlineNotification kind="error" title="Login failed" subtitle={error} hideCloseButton lowContrast />}
        <Button type="submit" disabled={!token}>
          Sign in
        </Button>
      </form>
    </div>
  );
}

export default function App() {
  const [role, setRole] = useState<Role | null>(null);
  // Always ask the API first: without a stored token it answers when it runs in open TEST mode.
  const [checking, setChecking] = useState(true);
  const [page, setPage] = useState<(typeof PAGES)[number]['id']>('overview');
  const [dark, setDark] = useState(() => localStorage.getItem(THEME_KEY) === 'dark');
  const [navOpen, setNavOpen] = useState(false);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const narrow = useNarrow();

  useEffect(() => {
    if (!checking) return;
    api
      .get<{ role: Role }>('/api/me')
      .then((me) => setRole(me.role))
      .catch(() => clearToken())
      .finally(() => setChecking(false));
  }, [checking]);

  useEffect(() => {
    localStorage.setItem(THEME_KEY, dark ? 'dark' : 'light');
    document.body.classList.toggle('theme-dark', dark);
  }, [dark]);

  const dismiss = useCallback((id: number) => setToasts((t) => t.filter((x) => x.id !== id)), []);
  const notify = useCallback<Notify>(
    (kind, title, subtitle) => {
      const id = Date.now() + Math.random();
      setToasts((t) => [...t.slice(-3), { id, kind, title, subtitle }]);
      setTimeout(() => dismiss(id), TOAST_MS);
    },
    [dismiss],
  );

  const worker = useWorker(canAct(role, 'operator'), notify);

  const logout = useCallback(() => {
    clearToken();
    setRole(null);
  }, []);

  const Current = PAGES.find((p) => p.id === page)!.view;

  return (
    <Theme theme={dark ? 'g100' : 'g10'}>
      {role === null ? (
        checking ? null : <Login onLogin={setRole} message={null} />
      ) : (
        <RoleContext.Provider value={role}>
          <ToastContext.Provider value={notify}>
            <Header aria-label="Trading Platform">
              <SkipToContent />
              {narrow && <HeaderMenuButton aria-label={navOpen ? 'Close menu' : 'Open menu'} isActive={navOpen} onClick={() => setNavOpen((o) => !o)} />}
              <HeaderName prefix="IBM">Trading Platform</HeaderName>
              <HeaderGlobalBar>
                <Tag type="gray">{role}</Tag>
                <HeaderGlobalAction aria-label={dark ? 'Switch to light theme' : 'Switch to dark theme'} onClick={() => setDark((d) => !d)}>
                  {dark ? <Light /> : <Asleep />}
                </HeaderGlobalAction>
                <HeaderGlobalAction aria-label="Sign out" onClick={logout}>
                  <Logout />
                </HeaderGlobalAction>
              </HeaderGlobalBar>
            </Header>
            <SideNav
              aria-label="Navigation"
              expanded={narrow ? navOpen : true}
              isFixedNav={!narrow}
              isChildOfHeader={narrow}
              onOverlayClick={() => setNavOpen(false)}
            >
              <SideNavItems>
                {PAGES.map((p) => (
                  <SideNavLink
                    key={p.id}
                    href="#"
                    isActive={p.id === page}
                    onClick={(e: React.MouseEvent) => {
                      e.preventDefault();
                      setPage(p.id);
                      setNavOpen(false);
                    }}
                  >
                    {p.label}
                  </SideNavLink>
                ))}
              </SideNavItems>
            </SideNav>
            <Content id="main-content" className="app-content">
              <WorkerContext.Provider value={worker}>
                <WorkerBanner worker={worker} canRun={canAct(role, 'operator')} />
                <Current />
              </WorkerContext.Provider>
            </Content>
            <ToastHost toasts={toasts} dismiss={dismiss} />
            <Disclaimer text={DISCLAIMER_TEXT} />
          </ToastContext.Provider>
        </RoleContext.Provider>
      )}
    </Theme>
  );
}
