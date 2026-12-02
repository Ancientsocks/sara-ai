import { render, screen, fireEvent } from '@testing-library/react';
import App from './App.jsx';
import { describe, it, expect } from 'vitest';

describe('App', () => {
  it('increments', () => {
    render(<App />);
    const btn = screen.getByRole('button');
    fireEvent.click(btn);
    expect(btn.textContent).toContain('1');
  });
});
