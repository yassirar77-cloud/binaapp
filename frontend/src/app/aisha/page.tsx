import type { Metadata } from 'next'

import AishaSalesClient from './AishaSalesClient'

export const metadata: Metadata = {
  title: 'Aisha Voice Order: pelanggan order dengan suara di meja',
  description:
    'Pelanggan imbas kod QR di meja dan order dengan suara. Pesanan terus berbunyi pada aplikasi cashier restoran anda. Langganan bulanan atau tahunan.',
  alternates: { canonical: '/aisha' },
}

export default function AishaPage() {
  return <AishaSalesClient />
}
