import { createContext, useContext } from 'react';
import type { Role } from './api';
import type { WorkerControl } from './hooks';

export const RoleContext = createContext<Role | null>(null);
export const useRole = () => useContext(RoleContext);

export const WorkerContext = createContext<WorkerControl | null>(null);
export const useWorkerControl = () => useContext(WorkerContext);

export type ToastKind = 'success' | 'error' | 'info' | 'warning';
export type Notify = (kind: ToastKind, title: string, subtitle?: string) => void;
export const ToastContext = createContext<Notify>(() => undefined);
export const useToast = () => useContext(ToastContext);
