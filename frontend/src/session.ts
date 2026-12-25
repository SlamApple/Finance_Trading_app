import { createContext, useContext } from 'react';
import type { Role } from './api';

export const RoleContext = createContext<Role | null>(null);
export const useRole = () => useContext(RoleContext);
