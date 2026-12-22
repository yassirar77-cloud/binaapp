import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { loadOwnerRiders } from './ownerRiders';

const ids = Array.from({ length: 268 }, (_, i) => `site-${i}`);

describe('loadOwnerRiders', () => {
  beforeEach(() => {
    vi.spyOn(console, 'warn').mockImplementation(() => {});
  });
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('asks once, however many outlets the owner has', async () => {
    const load = vi.fn(async () => [{ id: 'r1' }]);
    expect(await loadOwnerRiders(ids, load)).toEqual([{ id: 'r1' }]);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('does not ask again when the owner has no riders', async () => {
    const load = vi.fn(async () => []);
    expect(await loadOwnerRiders(ids, load)).toEqual([]);
    expect(load).toHaveBeenCalledTimes(1);
  });

  it('tries another outlet when one fails', async () => {
    const load = vi.fn(async (id: string) => {
      if (id === 'site-0') throw new Error('500');
      return [{ id: 'r1' }];
    });
    expect(await loadOwnerRiders(ids, load)).toEqual([{ id: 'r1' }]);
    expect(load).toHaveBeenCalledTimes(2);
  });

  it('gives up after a few failures', async () => {
    const load = vi.fn(async () => {
      throw new Error('down');
    });
    expect(await loadOwnerRiders(ids, load)).toEqual([]);
    expect(load).toHaveBeenCalledTimes(3);
  });

  it('asks nothing without outlets', async () => {
    const load = vi.fn(async () => []);
    expect(await loadOwnerRiders([], load)).toEqual([]);
    expect(load).not.toHaveBeenCalled();
  });
});
