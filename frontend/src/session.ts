import { createContext, useContext } from 'react';
import type { Role } from './api';
import type { AutoTrade } from './hooks';

export const RoleContext = createContext<Role | null>(null);
export const useRole = () => useContext(RoleContext);

export const AutoTradeContext = createContext<AutoTrade | null>(null);
export const useAutoTradeResult = () => useContext(AutoTradeContext);
