import { Button, Pagination, TextInput } from '@carbon/react';
import { Download } from '@carbon/icons-react';
import { useState } from 'react';
import { api } from '../api';
import { Busy, ErrorNote, SimpleTable } from '../components';
import { ts } from '../format';
import { useApi } from '../hooks';
import { useToast } from '../session';

interface AuditRow {
  id: number;
  ts: string;
  mode: string;
  category: string;
  action: string;
  actor: string;
  details: string;
}

export function Audit() {
  const [category, setCategory] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(50);
  const audit = useApi<AuditRow[]>('/api/audit', { category, search, limit: size, offset: (page - 1) * size });
  const rows = audit.data ?? [];
  const toast = useToast();
  const download = () => api.download('/api/audit/export', { category, search }, 'audit-log.csv').catch(() => toast('error', 'Export failed'));
  return (
    <div>
      <h2 className="page-title">Audit log</h2>
      <p>Append-only record of every decision: signals, rejections, orders, risk events, settings changes and mode switches.</p>
      <div className="toolbar">
        <TextInput id="audit-cat" labelText="Category (e.g. risk, execution, alert)" value={category} onChange={(e) => { setCategory(e.target.value.trim()); setPage(1); }} />
        <TextInput id="audit-search" labelText="Search" value={search} onChange={(e) => { setSearch(e.target.value); setPage(1); }} />
        <Button kind="tertiary" renderIcon={Download} onClick={download}>
          Export CSV
        </Button>
      </div>
      <Busy loading={audit.loading} />
      <ErrorNote message={audit.error} />
      <SimpleTable
        rows={rows}
        empty="No entries."
        columns={[
          { header: 'Time', cell: (r) => ts(r.ts) },
          { header: 'Mode', cell: (r) => r.mode },
          { header: 'Category', cell: (r) => r.category },
          { header: 'Action', cell: (r) => r.action },
          { header: 'Actor', cell: (r) => r.actor },
          { header: 'Details', cell: (r) => <code>{r.details}</code> },
        ]}
      />
      <Pagination
        page={page}
        pageSize={size}
        pageSizes={[25, 50, 100]}
        totalItems={(page - 1) * size + rows.length + (rows.length === size ? 1 : 0)}
        onChange={({ page: p, pageSize }: { page: number; pageSize: number }) => { setPage(p); setSize(pageSize); }}
      />
    </div>
  );
}
