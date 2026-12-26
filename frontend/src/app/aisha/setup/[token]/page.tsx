import type { Metadata } from 'next'

import AishaSetupClient from './AishaSetupClient'

export const metadata: Metadata = {
  title: 'Aisha Voice Order: tetapan restoran',
  robots: { index: false, follow: false },
  // The link is the owner's secret: it is never sent on to another site as a referrer.
  referrer: 'no-referrer',
}

export default function AishaSetupPage({ params }: { params: { token: string } }) {
  return <AishaSetupClient token={params.token} />
}
