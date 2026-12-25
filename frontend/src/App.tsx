import {
  Button,
  Content,
  Header,
  HeaderGlobalAction,
  HeaderGlobalBar,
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
import { Logout } from '@carbon/icons-react';
import { useCallback, useEffect, useState } from 'react';
import { api, ApiError, canAct, clearToken, setToken, type Role } from './api';
import { AutoTradeBanner, Disclaimer, DISCLAIMER_TEXT } from './components';
import { useAutoTrade } from './hooks';
import { Audit } from './pages/Audit';
import { Backtests } from './pages/Backtests';
import { Costs } from './pages/Costs';
import { DailyBooks } from './pages/DailyBooks';
import { Overview } from './pages/Overview';
import { PositionsOrders } from './pages/PositionsOrders';
import { Profiles } from './pages/Profiles';
import { Scanner } from './pages/Scanner';
import { Settings } from './pages/Settings';
import { Simulation } from './pages/Simulation';
import { Transactions } from './pages/Transactions';
import { AutoTradeContext, RoleContext } from './session';

export const PAGES = [
  { id: 'overview', label: 'Overview', view: Overview },
  { id: 'settings', label: 'Settings', view: Settings },
  { id: 'scanner', label: 'Scanner', view: Scanner },
  { id: 'simulation', label: 'Simulation', view: Simulation },
  { id: 'positions', label: 'Positions & orders', view: PositionsOrders },
  { id: 'transactions', label: 'Transactions', view: Transactions },
  { id: 'books', label: 'Daily books', view: DailyBooks },
  { id: 'profiles', label: 'Risk profiles', view: Profiles },
  { id: 'backtests', label: 'Backtests & gate', view: Backtests },
  { id: 'costs', label: 'Cost calculator', view: Costs },
  { id: 'audit', label: 'Audit log', view: Audit },
] as const;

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

  useEffect(() => {
    if (!checking) return;
    api
      .get<{ role: Role }>('/api/me')
      .then((me) => setRole(me.role))
      .catch(() => clearToken())
      .finally(() => setChecking(false));
  }, [checking]);

  const auto = useAutoTrade(canAct(role, 'operator'));

  const logout = useCallback(() => {
    clearToken();
    setRole(null);
  }, []);

  const Current = PAGES.find((p) => p.id === page)!.view;

  return (
    <Theme theme="g10">
      {role === null ? (
        checking ? null : <Login onLogin={setRole} message={null} />
      ) : (
        <RoleContext.Provider value={role}>
          <Header aria-label="Trading Platform">
            <SkipToContent />
            <HeaderName prefix="IBM">Trading Platform</HeaderName>
            <HeaderGlobalBar>
              <Tag type="gray">{role}</Tag>
              <HeaderGlobalAction aria-label="Sign out" onClick={logout}>
                <Logout />
              </HeaderGlobalAction>
            </HeaderGlobalBar>
          </Header>
          <SideNav aria-label="Navigation" expanded isFixedNav isChildOfHeader={false}>
            <SideNavItems>
              {PAGES.map((p) => (
                <SideNavLink key={p.id} href="#" isActive={p.id === page} onClick={(e: React.MouseEvent) => { e.preventDefault(); setPage(p.id); }}>
                  {p.label}
                </SideNavLink>
              ))}
            </SideNavItems>
          </SideNav>
          <Content id="main-content" className="app-content" style={{ marginLeft: '16rem' }}>
            <AutoTradeContext.Provider value={auto}>
              <AutoTradeBanner auto={auto} />
              <Current />
            </AutoTradeContext.Provider>
          </Content>
          <Disclaimer text={DISCLAIMER_TEXT} />
        </RoleContext.Provider>
      )}
    </Theme>
  );
}
