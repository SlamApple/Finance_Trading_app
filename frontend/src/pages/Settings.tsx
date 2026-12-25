import { Button, NumberInput, Select, SelectItem, TextInput } from '@carbon/react';
import { useEffect, useState } from 'react';
import { api, canAct } from '../api';
import { Busy, ErrorNote, SimpleTable } from '../components';
import { eur, ts } from '../format';
import { errorText, useApi } from '../hooks';
import { useRole } from '../session';
import type { Profile, SettingsData } from '../types';

export function Settings() {
  const role = useRole();
  const settings = useApi<SettingsData>('/api/settings');
  const profiles = useApi<{ profiles: Profile[] }>('/api/profiles');
  const [capital, setCapital] = useState('2000');
  const [reason, setReason] = useState('');
  const [depot, setDepot] = useState('pure');
  const [profile, setProfile] = useState('conservative');
  const [source, setSource] = useState('synthetic');
  const [winP, setWinP] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const s = settings.data;

  useEffect(() => {
    if (!s) return;
    setCapital(String(Number(s.starting_capital)));
    setDepot(s.depot);
    setProfile(s.profile);
    setSource(s.data_source);
    setWinP(Object.fromEntries(s.strategies.map((k) => [k, s.win_probability[k] ?? s.default_win_probability])));
  }, [s]);

  if (!s) return <><h2 className="page-title">Settings</h2><Busy loading={settings.loading} /><ErrorNote message={settings.error} /></>;

  const isAdmin = canAct(role, 'admin');
  const canEdit = canAct(role, 'operator');

  const save = async () => {
    setError(null);
    setSaved(false);
    const body: Record<string, unknown> = {
      depot,
      profile,
      data_source: source,
      win_probability: Object.fromEntries(Object.entries(winP).map(([k, v]) => [k, String(v)])),
    };
    if (isAdmin && Number(capital) !== Number(s.starting_capital)) {
      body.starting_capital = String(capital);
      body.capital_reason = reason;
    }
    try {
      await api.put('/api/settings', body);
      setSaved(true);
      settings.reload();
    } catch (e) {
      setError(errorText(e));
    }
  };

  return (
    <div>
      <h2 className="page-title">Settings</h2>
      <ErrorNote message={error ?? settings.error} />
      {saved && <p role="status">Saved.</p>}
      <div className="section" style={{ maxWidth: '28rem' }}>
        <NumberInput
          id="capital"
          label="Starting capital (EUR)"
          helperText={isAdmin ? 'Editing the capital is audited. Equity = capital + cumulative net result.' : 'Only an admin can change the capital.'}
          min={100}
          max={10000000}
          step={100}
          value={Number(capital)}
          disabled={!isAdmin}
          onChange={(_e: unknown, state: { value: string | number }) => setCapital(String(state.value))}
        />
        <TextInput id="reason" labelText="Reason for capital change" value={reason} disabled={!isAdmin} onChange={(e) => setReason(e.target.value)} />
        <Select id="depot" labelText="Depot (cost model)" value={depot} disabled={!canEdit} onChange={(e) => setDepot(e.target.value)}>
          <SelectItem value="pure" text="Pure Depot – 1 € flat via gettex" />
          <SelectItem value="classic" text="Classic – 4,90 € + 0,25 % (min 9,90 €)" />
        </Select>
        <Select id="profile" labelText="Risk profile" value={profile} disabled={!canEdit} onChange={(e) => setProfile(e.target.value)}>
          {(profiles.data?.profiles ?? []).map((p) => (
            <SelectItem key={p.name} value={p.name} text={p.name} />
          ))}
        </Select>
        <Select id="source" labelText="Market data" value={source} disabled={!canEdit} onChange={(e) => setSource(e.target.value)}>
          <SelectItem value="synthetic" text="Synthetic (demo only – random, not real prices)" />
          <SelectItem value="delayed" text="Delayed (yfinance, paper trading)" />
        </Select>
        <h4 style={{ marginTop: '1.5rem' }}>Assumed win probability per strategy</h4>
        <p>These are assumptions that feed the cost gate. Calibrate them from out-of-sample backtests, never from hope.</p>
        {s.strategies.map((k) => (
          <TextInput
            key={k}
            id={`winp-${k}`}
            labelText={k}
            value={winP[k] ?? ''}
            disabled={!canEdit}
            helperText="between 0.05 and 0.95"
            onChange={(e) => setWinP({ ...winP, [k]: e.target.value })}
          />
        ))}
        <div className="toolbar" style={{ marginTop: '1rem' }}>
          <Button onClick={save} disabled={!canEdit}>
            Save settings
          </Button>
        </div>
      </div>
      <div className="section">
        <SimpleTable
          title="Capital history"
          rows={s.capital_history}
          empty="No capital changes yet."
          columns={[
            { header: 'Time', cell: (r) => ts(r.ts) },
            { header: 'Old', numeric: true, cell: (r) => eur(r.old_value) },
            { header: 'New', numeric: true, cell: (r) => eur(r.new_value) },
            { header: 'By', cell: (r) => r.changed_by },
            { header: 'Reason', cell: (r) => r.reason },
          ]}
        />
      </div>
    </div>
  );
}
