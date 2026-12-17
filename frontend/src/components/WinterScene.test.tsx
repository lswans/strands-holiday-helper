import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { WinterScene } from './WinterScene';

describe('WinterScene', () => {
  it('is decorative and hidden from assistive tech', () => {
    render(<WinterScene />);
    const scene = screen.getByTestId('winter-scene');
    expect(scene).toHaveAttribute('aria-hidden', 'true');
    expect(scene.querySelectorAll('.winter-flake').length).toBeGreaterThan(20);
    expect(scene.querySelector('.winter-snowman')).not.toBeNull();
  });
});
