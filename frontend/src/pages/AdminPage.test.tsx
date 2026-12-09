import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, test, vi } from 'vitest';
import AdminPage from './AdminPage';

const account = vi.hoisted(() => ({ role: 'user' }));
vi.mock('../contexts/AuthContext', () => ({ useAuth: () => ({ user: account }) }));
vi.mock('../axios', () => ({ ensureValidToken: vi.fn(async () => 'test-token') }));
vi.mock('../config/apiBaseUrl', () => ({ resolveApiBaseUrl: () => '/api' }));
vi.mock('../components/Footer', () => ({ default: () => null }));

describe('administration access', () => {
  beforeEach(() => { account.role = 'user'; vi.unstubAllGlobals(); });

  test('regular users see an access message without requesting user records', () => {
    const fetch = vi.fn();
    vi.stubGlobal('fetch', fetch);
    render(<AdminPage />);
    expect(screen.getByRole('alert')).toHaveTextContent('Administrator access required');
    expect(fetch).not.toHaveBeenCalled();
  });

  test('an administrator can save unchanged roles for string account IDs', async () => {
    account.role = 'admin';
    const fetch = vi.fn(async (_url: string, options?: RequestInit) => ({
      ok: true,
      json: async () => options?.method === 'PUT'
        ? { id: 'uuid-account', roles: ['user'] }
        : [{ id: 'uuid-account', email: 'member@example.com', name: 'Member', roles: ['user'] }],
    }));
    vi.stubGlobal('fetch', fetch);
    render(<AdminPage />);
    expect(await screen.findByText('member@example.com')).toBeVisible();
    await userEvent.click(screen.getByRole('button', { name: 'Save' }));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/admin/users/uuid-account/roles', expect.objectContaining({
      method: 'PUT', body: '["user"]', headers: expect.objectContaining({ Authorization: 'Bearer test-token' }),
    })));
    expect(screen.queryByText(/Error:/)).toBeNull();
  });
});
