import Link from 'next/link'

/**
 * Home page section: Aisha Voice Order, a separate subscription any
 * restaurant can buy (no BinaApp account needed). The details, the price
 * and the checkout live on /aisha.
 */
export default function LandingAisha() {
  return (
    <section id="aisha" className="bg-white py-20 lg:py-24 px-8 border-t border-ink-100">
      <div className="max-w-[1200px] mx-auto grid grid-cols-1 lg:grid-cols-2 gap-12 lg:gap-16 items-center">
        <div>
          <div className="flex items-center gap-3 mb-4">
            <span className="font-geist-mono text-xs tracking-[.12em] uppercase text-brand-600 font-semibold">
              — Aisha Voice Order
            </span>
            <span className="bg-volt-400 text-ink-950 font-geist-mono font-bold text-[11px] px-2.5 py-0.5 rounded-full tracking-[.08em]">
              BARU
            </span>
          </div>
          <h2 className="font-geist font-bold text-3xl sm:text-4xl lg:text-[48px] leading-[1.05] tracking-[-0.04em] text-ink-900 mb-5">
            Pelanggan order dengan suara.<br />
            Terus sampai ke kaunter.
          </h2>
          <p className="font-geist text-lg leading-relaxed text-ink-600 mb-8 max-w-[520px]">
            Untuk restoran dan kedai makan: pelanggan imbas kod QR di meja dan sebut pesanan. Aisha, pelayan suara,
            menghantar pesanan itu ke aplikasi cashier anda. Langganan berasingan, tanpa perlu akaun BinaApp.
          </p>
          <Link
            href="/aisha"
            className="inline-block font-geist font-bold text-base text-white bg-ink-900 hover:bg-ink-800 px-7 py-4 rounded-xl transition-colors"
          >
            Lihat Aisha Voice Order →
          </Link>
        </div>

        <ol className="flex flex-col gap-4">
          {[
            ['Imbas', 'Pelanggan imbas kod QR di meja. Tiada aplikasi untuk dimuat turun.'],
            ['Sebut', 'Aisha ambil pesanan dalam Bahasa Melayu, Inggeris atau campur, dan ulang semula sebelum hantar.'],
            ['Sampai', 'Pesanan berbunyi pada aplikasi cashier dengan nombor meja.'],
          ].map(([title, body], i) => (
            <li key={title} className="flex gap-4 bg-ink-50 border border-ink-100 rounded-2xl p-5">
              <span className="flex-none w-9 h-9 rounded-full bg-brand-500 text-white font-geist font-bold text-sm flex items-center justify-center">
                {i + 1}
              </span>
              <div>
                <h3 className="font-geist font-semibold text-lg text-ink-900">{title}</h3>
                <p className="font-geist text-base leading-relaxed text-ink-600">{body}</p>
              </div>
            </li>
          ))}
        </ol>
      </div>
    </section>
  )
}
