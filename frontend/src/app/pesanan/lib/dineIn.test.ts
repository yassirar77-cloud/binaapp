import { describe, expect, it } from 'vitest';
import { deliveryNextStep, dineInNextStep, isDineIn, orderDiscount, orderNextStep } from './dineIn';

describe('dine-in orders', () => {
  it('only orders marked dine_in are dine-in (older rows have no order_type)', () => {
    expect(isDineIn({ order_type: 'dine_in' })).toBe(true);
    expect(isDineIn({ order_type: 'delivery' })).toBe(false);
    expect(isDineIn({})).toBe(false);
  });

  it('walks the kitchen through preparing → ready → completed, never a rider step', () => {
    const seen: string[] = [];
    let status = 'confirmed';
    for (let i = 0; i < 5; i++) {
      const step = dineInNextStep(status);
      if (!step) break;
      seen.push(step.next);
      status = step.next;
    }
    expect(seen).toEqual(['preparing', 'ready', 'completed']);
  });

  it('offers nothing before acceptance or after the end', () => {
    for (const status of ['pending', 'completed', 'cancelled', 'rejected', 'delivering']) {
      expect(dineInNextStep(status)).toBeNull();
    }
  });

  it('adds voucher and points discounts, tolerating rows without the columns', () => {
    expect(orderDiscount({ discount_amount: 3, loyalty_discount: 5 })).toBe(8);
    expect(orderDiscount({})).toBe(0);
  });

  it('lets a shop without a rider take a delivery order all the way to delivered', () => {
    const seen: string[] = [];
    let status = 'confirmed';
    for (let i = 0; i < 6; i++) {
      const step = deliveryNextStep(status);
      if (!step) break;
      seen.push(step.next);
      status = step.next;
    }
    expect(seen).toEqual(['preparing', 'ready', 'delivering', 'delivered']);
    expect(deliveryNextStep('picked_up')?.next).toBe('delivered');
    expect(deliveryNextStep('pending')).toBeNull();
    expect(deliveryNextStep('delivered')).toBeNull();
  });

  it('picks the step by order type', () => {
    expect(orderNextStep({ order_type: 'dine_in', status: 'ready' })?.next).toBe('completed');
    expect(orderNextStep({ order_type: 'delivery', status: 'ready' })?.next).toBe('delivering');
    expect(orderNextStep({ status: 'ready' })?.next).toBe('delivering');
  });
});
