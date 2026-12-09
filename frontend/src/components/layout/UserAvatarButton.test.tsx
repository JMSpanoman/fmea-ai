import React from 'react';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import { describe, expect, test, vi } from 'vitest';
import { UserAvatarButton } from './UserAvatarButton';

const account = vi.hoisted(() => ({ role: 'user', email: 'john@fotonconsulting.com' }));
vi.mock('../../contexts/AuthContext', () => ({ useAuth: () => ({ user: account, logout: vi.fn() }) }));

describe('administration menu', () => {
  test('a matching email without an admin role does not expose administration', async () => {
    account.role = 'user';
    render(<MemoryRouter><UserAvatarButton /></MemoryRouter>);
    await userEvent.click(screen.getByRole('button', { name: 'Account menu' }));
    expect(screen.queryByRole('menuitem', { name: 'Administration' })).toBeNull();
  });

  test('the server admin role exposes the administration destination', async () => {
    account.role = 'admin';
    render(<MemoryRouter><UserAvatarButton /></MemoryRouter>);
    await userEvent.click(screen.getByRole('button', { name: 'Account menu' }));
    expect(screen.getByRole('menuitem', { name: 'Administration' })).toHaveAttribute('href', '/admin');
  });
});
