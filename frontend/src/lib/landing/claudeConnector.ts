/**
 * BinaApp inside Claude: the connector URL and the copy shared by the home
 * page section (components/landing/LandingClaude.tsx) and the guide page
 * (app/claude/page.tsx).
 *
 * The URL is the backend's MCP endpoint (backend/app/mcp_server, see
 * docs/MCP_SERVER.md). It is the backend's public address, which is where
 * the sign-in page lives too, so it is not derived from NEXT_PUBLIC_API_URL
 * (that can point at a proxy path).
 */
export const CLAUDE_CONNECTOR_URL = 'https://binaapp-backend.onrender.com/mcp'

export const CLAUDE_GUIDE_PATH = '/claude'

export const CLAUDE_EXAMPLE_PROMPT =
  'Buatkan website BinaApp untuk kedai saya. Nama kedai: Kedai Kak Yah. ' +
  'Kami jual nasi lemak (RM5.50) dan teh tarik (RM2.50) di Seksyen 7, Shah Alam. ' +
  'Buka setiap hari 7 pagi hingga 2 petang. WhatsApp 0123456789.'

export const CLAUDE_STEPS = [
  {
    title: 'Tambah BinaApp dalam Claude',
    body: 'Buka Claude, pergi ke Settings → Connectors → Add custom connector, kemudian tampal pautan BinaApp.',
  },
  {
    title: 'Log masuk akaun BinaApp',
    body: 'Claude akan buka halaman log masuk BinaApp. Masukkan e-mel dan kata laluan BinaApp anda, kemudian benarkan sambungan.',
  },
  {
    title: 'Sembang, semak, terbitkan',
    body: 'Beritahu Claude tentang kedai anda. Claude tanya apa yang kurang, jana draf, beri pautan pratonton, dan terbitkan bila anda setuju.',
  },
] as const

export const CLAUDE_FAQS = [
  {
    q: 'Perlu bayar lebih untuk guna BinaApp dalam Claude?',
    a: 'Tidak. Ia guna pelan dan kuota BinaApp anda yang sedia ada. Menjana dan menerbitkan website dari Claude dikira sama seperti di binaapp.my. Anda perlukan akaun Claude sendiri.',
  },
  {
    q: 'Adakah Claude nampak kata laluan saya?',
    a: 'Tidak. Anda taip kata laluan hanya di halaman log masuk BinaApp. Claude hanya menerima kebenaran untuk menjana dan menerbitkan website bagi pihak anda.',
  },
  {
    q: 'Apa yang Claude boleh buat dengan akaun saya?',
    a: 'Lihat pelan dan senarai website anda, semak nama subdomain, jana draf website, terbitkan website selepas anda setuju, dan tukar nombor WhatsApp website. Bayaran dan tukar pelan kekal di binaapp.my.',
  },
  {
    q: 'Apa yang belum boleh dibuat dari Claude?',
    a: 'Muat naik gambar sendiri, sistem penghantaran dan suntingan terperinci belum ada dalam Claude. Website dijana dengan imej AI, dan anda boleh sunting selebihnya di papan pemuka BinaApp.',
  },
  {
    q: 'Macam mana nak putuskan sambungan?',
    a: 'Buang BinaApp daripada senarai Connectors dalam tetapan Claude. Jika perlukan bantuan, hubungi support.team@binaapp.my.',
  },
] as const
