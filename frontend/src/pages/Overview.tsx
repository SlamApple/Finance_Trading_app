import { Button, InlineNotification, Modal, PasswordInput, Tag, TextInput } from '@carbon/react';
import { useEffect, useState } from 'react';
import { api, canAct, setToken } from '../api';
import { EquityChart, PnlBars } from '../charts';
import { Busy, ErrorNote, Stat } from '../components';
import { eur, pnlClass } from '../format';
import { errorText, useApi } from '../hooks';
import { useRole, useToast, useWorkerControl } from '../session';
import type { DailyBook, Status } from '../types';

const PHRASE = 'ACTIVATE LIVE TRADING';
const MIN_TOKEN = 24;

export function Overview() {
  const role = useRole();
  const toast = useToast();
  const status = useApi<Status>('/api/status', undefined, 10000);
  const books = useApi<DailyBook[]>('/api/daily-books', { limit: 60 }, 10000);
  const [error, setError] = useState<string | null>(null);
  const [modal, setModal] = useState(false);
  const [phrase, setPhrase] = useState('');
  const [adminToken, setAdminToken] = useState('');
  const needsToken = role !== 'admin'; // the admin token is asked for only here, when leaving TEST mode
  const s = status.data;
  const firstRun = needsToken && s !== null && !s.admin_configured; // no admin token exists yet: choose one here

  // The auto trade worker books a day in the background: show its result as soon as it is done.
  const workerRuns = useWorkerControl()?.runs ?? 0;
  const { reload: reloadStatus } = status;
  const { reload: reloadBooks } = books;
  useEffect(() => {
    if (workerRuns > 0) {
      reloadStatus();
      reloadBooks();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [workerRuns]);

  const run = async (fn: () => Promise<unknown>, done?: string) => {
    setError(null);
    try {
      await fn();
      status.reload();
      if (done) toast('success', done);
    } catch (e) {
      setError(errorText(e));
      toast('error', 'Action failed', errorText(e));
    }
  };

  const oldestFirst = [...(books.data ?? [])].reverse();
  const pnl = s && Number(s.equity) - Number(s.starting_capital);

  return (
    <div>
      <h2 className="page-title">Overview</h2>
      <Busy loading={status.loading} />
      <ErrorNote message={status.error ?? error} />
      {s && (
        <>
          {s.killed && <InlineNotification kind="error" title="Kill switch active" subtitle="No new simulation runs or orders are allowed." hideCloseButton lowContrast />}
          <div className={`hero ${s.mode === 'ACTIVE' ? 'hero--active' : ''}`}>
            <div>
              <div className="hero-label">Equity</div>
              <div className="hero-value">{eur(s.equity)}</div>
              <div className={`hero-delta ${pnlClass(pnl)}`}>
                {eur(pnl)} since the start with {eur(s.starting_capital)}
              </div>
            </div>
            <Tag type={s.mode === 'ACTIVE' ? 'red' : 'blue'} size="md">
              {s.mode} mode
            </Tag>
          </div>
          <div className="tiles">
            <Stat label="Last day net P&L" value={s.last_book ? eur(s.last_book.net_pnl) : '–'} tone={s.last_book?.net_pnl} />
            <Stat label="Risk profile" value={s.profile} />
            <Stat label="Depot" value={s.depot === 'pure' ? 'Pure Depot (gettex)' : 'Classic (Xetra)'} />
            <Stat label="Data" value={s.data_source} />
          </div>
          <div className="section">
            <h4>Equity (end of day)</h4>
            <EquityChart points={oldestFirst.map((b) => ({ x: b.day, y: Number(b.closing_equity) }))} label="End-of-day equity" />
          </div>
          <div className="section">
            <h4>Net P&amp;L per day</h4>
            <PnlBars points={oldestFirst.map((b) => ({ x: b.day, y: Number(b.net_pnl) }))} label="Net P&L per day" />
          </div>
          <div className="section">
            <h4>ACTIVE mode (real money)</h4>
            {s.active_blockers.length > 0 ? (
              <InlineNotification kind="warning" title="ACTIVE mode is locked" subtitle={s.active_blockers.join(' · ')} hideCloseButton lowContrast />
            ) : (
              <p>All safeguards are satisfied.</p>
            )}
          </div>
          <div className="toolbar">
            {canAct(role, 'operator') && !s.killed && (
              <Button kind="danger" onClick={() => run(() => api.post('/api/kill'), 'Kill switch activated; positions are flattened')}>
                Kill switch
              </Button>
            )}
            {canAct(role, 'admin') && s.killed && (
              <Button kind="tertiary" onClick={() => run(() => api.post('/api/kill/release'), 'Kill switch released')}>
                Release kill switch
              </Button>
            )}
            {canAct(role, 'operator') && s.mode === 'TEST' && (
              <Button kind="danger--tertiary" onClick={() => setModal(true)}>
                Switch to ACTIVE…
              </Button>
            )}
            {canAct(role, 'admin') && s.mode === 'ACTIVE' && (
              <Button kind="tertiary" onClick={() => run(() => api.post('/api/mode', { mode: 'TEST' }), 'Back in TEST mode')}>
                Back to TEST
              </Button>
            )}
          </div>
          <Modal
            open={modal}
            danger
            modalHeading="Switch to ACTIVE mode"
            primaryButtonText="Switch"
            secondaryButtonText="Cancel"
            primaryButtonDisabled={phrase !== PHRASE || (needsToken && adminToken.length < (firstRun ? MIN_TOKEN : 1))}
            onRequestClose={() => setModal(false)}
            onRequestSubmit={() => {
              const token = needsToken ? adminToken : undefined;
              setModal(false);
              void run(async () => {
                if (token && firstRun) await api.post('/api/admin-token', { token });
                await api.post('/api/mode', { mode: 'ACTIVE', confirm: phrase }, token);
                if (token) {
                  // From now on every request needs a token: keep it for this tab and reload the session.
                  setToken(token);
                  window.location.reload();
                }
              });
              setPhrase('');
              setAdminToken('');
            }}
          >
            <p>Real orders will be placed with real money. Profit is not guaranteed and you can lose capital.</p>
            {needsToken && (
              <>
                {firstRun && (
                  <p>
                    No admin token exists yet. Choose one (at least {MIN_TOKEN} characters). It is stored only as a hash and cannot be shown again, so write it down. ACTIVE mode always needs it.
                  </p>
                )}
                <PasswordInput
                  id="admin-token"
                  labelText={firstRun ? 'New admin API token' : 'Admin API token'}
                  value={adminToken}
                  onChange={(e) => setAdminToken(e.target.value)}
                  autoComplete="off"
                />
              </>
            )}
            <TextInput id="confirm-phrase" labelText={`Type "${PHRASE}" to confirm`} value={phrase} onChange={(e) => setPhrase(e.target.value)} />
          </Modal>
        </>
      )}
    </div>
  );
}
