-- ==========================================================================
-- PREPARED, NOT RUN: hide obvious junk test sites from search engines
-- ==========================================================================
-- Sets websites.noindex = TRUE for test sites with keyboard-mash names
-- ("Vbbbb", "gggggg", ...). It deletes nothing, unpublishes nothing and does
-- not change any page: each site stays live at its address and only gains a
-- "noindex" tag and header (see backend/migrations/078_website_noindex.sql).
--
-- BEFORE RUNNING
--   1. Apply backend/migrations/078_website_noindex.sql (adds the column).
--   2. Deploy the backend that reads the column. Until then the flag is
--      stored but has no effect.
--   3. Read the lists below and remove any site you want to keep in Google.
--
-- The lists were made on 24 Dec 2026 from the 178 sites with status
-- 'published'. Every statement matches on subdomain AND status, so a site
-- created later with one of these names in another state is not touched.
--
-- It takes up to 60 seconds for a running backend to notice the flag, and
-- days to weeks for Google to drop a page after it next crawls it.
-- ==========================================================================


-- --------------------------------------------------------------------------
-- LIST 1 (54 sites): keyboard-mash names, all owned by an admin account.
-- This is the list the statement below flags.
-- --------------------------------------------------------------------------
--   subdomain              site name              created     owner account
--   bbnnn                  Ggggg                  2026-01-18  admin
--   ertggh                 Ertyu                  2026-01-18  admin
--   gkfkfdkdk              Hgfjfj                 2026-01-18  admin
--   joooo                  Myyyy                  2026-01-18  admin
--   wdfgghh                Ffghjkk                2026-01-18  admin
--   gfgggfgf               hthrhgr                2026-01-19  admin
--   hfhfghghfhfg           fgfhghdffhds           2026-01-19  admin
--   tttttt                 Wwwww                  2026-01-19  admin
--   ddfffgg                Ffffgg                 2026-01-20  admin
--   dfffffgh               Hhhdssddd              2026-01-20  admin
--   ghhfgd                 gdgdfgdfkj             2026-01-20  admin
--   redzdfsf               terrrrrrf              2026-01-20  admin
--   wooo                   tooo                   2026-02-08  admin
--   ryy                    Ryyyy                  2026-02-11  admin
--   tyui                   tyuo                   2026-02-11  admin
--   tyuiik                 Tyuii                  2026-02-11  admin
--   weryu                  Weryu                  2026-02-11  admin
--   ghiii                  Ghjjj                  2026-02-12  admin
--   huyyyj                 huyyy                  2026-04-26  admin
--   kikopp                 kikoppp                2026-04-26  admin
--   kitppp                 kitPPP                 2026-04-26  admin
--   klppp                  klppp                  2026-04-26  admin
--   yuilop                 yuiol                  2026-04-26  admin
--   juio                   juio                   2026-05-09  admin
--   hirip                  huiop                  2026-05-17  admin
--   jkliop                 hyui                   2026-05-17  admin
--   bbbbbb                 bbbb                   2026-06-01  admin
--   bnb                    BNNN                   2026-06-01  admin
--   mikkkll                siko                   2026-06-01  admin
--   hjhhh                  hjhhhh                 2026-06-02  admin
--   vyui                   vyui                   2026-06-02  admin
--   kiii                   kiii                   2026-07-05  admin
--   bbhh                   Jjjj                   2026-07-07  admin
--   ffdddddf               Gggfded                2026-07-08  admin
--   gggggg                 Ggggg                  2026-07-08  admin
--   kiop                   Kiop                   2026-07-08  admin
--   tyuio                  tyuii                  2026-07-08  admin
--   werr                   werrr                  2026-07-08  admin
--   yuiii                  Yuiii                  2026-07-08  admin
--   ddffffg                Ggggggggg              2026-07-09  admin
--   ertyu                  Ertyu                  2026-07-09  admin
--   ffffff                 Vbbbb                  2026-07-09  admin
--   fffffff                Ffffffrrr              2026-07-09  admin
--   reerr                  Ffggggggh              2026-07-09  admin
--   dfgdrfefefe            ggnhgrgereger          2026-07-10  admin
--   ffggg                  Fffgg                  2026-07-10  admin
--   xffffff                Ddffff                 2026-07-10  admin
--   hhhhh                  gggggg                 2026-07-13  admin
--   ttygg                  tyuu                   2026-07-30  admin
--   trrrrr                 Rtrrrr                 2026-08-05  admin
--   werttyy                werty                  2026-08-17  admin
--   ttghhhj                yuuyhhhh               2026-08-20  admin
--   werrtt                 ertyy                  2026-08-20  admin
--   yuhhh                  YUHH                   2026-09-07  admin

-- Step A (read-only): look at exactly what would be flagged.
SELECT subdomain, name, status, created_at::date AS created, noindex
FROM public.websites
WHERE status = 'published'
  AND subdomain IN (
    'bbnnn', 'ertggh', 'gkfkfdkdk', 'joooo', 'wdfgghh', 'gfgggfgf', 'hfhfghghfhfg', 'tttttt',
    'ddfffgg', 'dfffffgh', 'ghhfgd', 'redzdfsf', 'wooo', 'ryy', 'tyui', 'tyuiik', 'weryu',
    'ghiii', 'huyyyj', 'kikopp', 'kitppp', 'klppp', 'yuilop', 'juio', 'hirip', 'jkliop',
    'bbbbbb', 'bnb', 'mikkkll', 'hjhhh', 'vyui', 'kiii', 'bbhh', 'ffdddddf', 'gggggg', 'kiop',
    'tyuio', 'werr', 'yuiii', 'ddffffg', 'ertyu', 'ffffff', 'fffffff', 'reerr', 'dfgdrfefefe',
    'ffggg', 'xffffff', 'hhhhh', 'ttygg', 'trrrrr', 'werttyy', 'ttghhhj', 'werrtt', 'yuhhh'
  )
ORDER BY created_at;

-- Step B: flag them. Expect "UPDATE 54" the first time, "UPDATE 0" after that.
BEGIN;
UPDATE public.websites
SET noindex = TRUE
WHERE status = 'published'
  AND noindex IS DISTINCT FROM TRUE
  AND subdomain IN (
    'bbnnn', 'ertggh', 'gkfkfdkdk', 'joooo', 'wdfgghh', 'gfgggfgf', 'hfhfghghfhfg', 'tttttt',
    'ddfffgg', 'dfffffgh', 'ghhfgd', 'redzdfsf', 'wooo', 'ryy', 'tyui', 'tyuiik', 'weryu',
    'ghiii', 'huyyyj', 'kikopp', 'kitppp', 'klppp', 'yuilop', 'juio', 'hirip', 'jkliop',
    'bbbbbb', 'bnb', 'mikkkll', 'hjhhh', 'vyui', 'kiii', 'bbhh', 'ffdddddf', 'gggggg', 'kiop',
    'tyuio', 'werr', 'yuiii', 'ddffffg', 'ertyu', 'ffffff', 'fffffff', 'reerr', 'dfgdrfefefe',
    'ffggg', 'xffffff', 'hhhhh', 'ttygg', 'trrrrr', 'werttyy', 'ttghhhj', 'werrtt', 'yuhhh'
  );
COMMIT;


-- --------------------------------------------------------------------------
-- LIST 2 (5 sites): keyboard-mash names owned by an account that is NOT an
-- admin. They look like tests, but they may belong to a real person trying
-- the product. Left commented out: uncomment only after you have checked.
-- --------------------------------------------------------------------------
--   subdomain              site name              created     owner account
--   kokkk                  kokk                   2026-02-24  not admin
--   emrio                  erto                   2026-03-02  not admin
--   aryyy                  waru                   2026-06-19  not admin
--   kioppp                 kiopp                  2026-06-19  not admin
--   hgggggg                tttttt                 2026-07-20  not admin

-- UPDATE public.websites
-- SET noindex = TRUE
-- WHERE status = 'published'
--   AND noindex IS DISTINCT FROM TRUE
--   AND subdomain IN (
--    'kokkk', 'emrio', 'aryyy', 'kioppp', 'hgggggg'
--   );


-- --------------------------------------------------------------------------
-- LIST 3 (85 sites): short or made-up names that look like tests but are not
-- plain keyboard mash (some are real words). Not flagged. Your decision:
-- copy the names you want hidden into the statement at the bottom.
-- --------------------------------------------------------------------------
--   subdomain              site name              created     owner account
--   jacoo                  Jklo                   2026-01-19  admin
--   makata                 Sikota                 2026-01-23  not admin
--   hnv                    Hv                     2026-01-25  not admin
--   miko                   Kiko                   2026-01-25  not admin
--   zomto                  zomato                 2026-02-02  admin
--   hujo                   hju                    2026-02-06  admin
--   jk3                    Jk3                    2026-02-06  admin
--   mikota                 sikota                 2026-02-06  admin
--   mero                   wero                   2026-02-08  admin
--   yoiuu                  youi                   2026-02-08  admin
--   tren                   Tre                    2026-02-10  admin
--   tyrr                   Tyrr                   2026-02-11  admin
--   yumu                   Yuyu                   2026-02-11  admin
--   doop                   Dooop                  2026-02-12  admin
--   jiji                   jiji                   2026-02-12  admin
--   juji                   juji                   2026-02-12  admin
--   kktaa                  Kktaa                  2026-02-12  admin
--   mitone                 Kitone                 2026-02-12  admin
--   simba                  sinb                   2026-02-12  admin
--   verto                  Verto                  2026-02-12  admin
--   tita                   Tita                   2026-02-13  admin
--   agi                    jiko                   2026-02-19  not admin
--   kitaa                  kots                   2026-02-21  not admin
--   yutr                   yutr                   2026-03-02  not admin
--   hyte                   hyte                   2026-03-26  not admin
--   kitayy                 kitayy                 2026-03-26  not admin
--   huji                   cunna                  2026-04-18  admin
--   kikin                  kikin                  2026-04-18  admin
--   metrooo                retro                  2026-04-18  admin
--   suman                  Samanta                2026-04-24  admin
--   gutu                   Guyu                   2026-04-25  admin
--   yas                    Sikl                   2026-04-25  admin
--   vevo                   Wevo                   2026-05-01  admin
--   trazan                 Tarzan                 2026-05-04  admin
--   monon                  sonon                  2026-05-06  admin
--   huil                   huil                   2026-05-07  admin
--   jiwa                   jiwa                   2026-05-15  admin
--   jukilp                 jukilop                2026-05-17  admin
--   jukip                  juklp                  2026-05-17  admin
--   sonata                 Donata                 2026-05-19  admin
--   boya                   Boya                   2026-05-21  no owner
--   jojo                   Jojo                   2026-05-21  no owner
--   kita                   Kita                   2026-05-21  no owner
--   vamp                   Vopm                   2026-05-23  admin
--   new                    New                    2026-05-27  no owner
--   batang                 Batang                 2026-05-31  admin
--   huyon                  Huyon                  2026-05-31  admin
--   ikan                   Paus                   2026-05-31  admin
--   basi                   basi                   2026-06-01  admin
--   bjo                    nho                    2026-06-01  admin
--   sunnnn                 Sunnnn                 2026-06-01  admin
--   bunny                  jonny                  2026-06-02  admin
--   ikannn                 Ikannnn                2026-06-02  admin
--   sik                    siko                   2026-06-06  not admin
--   fisho                  fiko                   2026-06-20  not admin
--   timun                  Timoo                  2026-06-20  not admin
--   ali                    ali                    2026-07-05  admin
--   mimba                  Zumba                  2026-07-06  admin
--   gogoo                  gogo                   2026-07-13  admin
--   misang                 Gisang                 2026-07-17  admin
--   jkr                    jkkll                  2026-07-19  admin
--   cinta                  Love                   2026-07-21  admin
--   tyi                    Ht                     2026-07-29  admin
--   madai                  Kedai                  2026-08-06  admin
--   tira                   Tyea                   2026-08-06  admin
--   hoxo                   Hoxkr                  2026-09-03  admin
--   emok                   Emk                    2026-09-07  admin
--   laut                   Ocean                  2026-09-07  admin
--   woa                    Emoss                  2026-09-07  admin
--   goki                   Gkop                   2026-09-10  admin
--   kop                    Shop                   2026-09-10  admin
--   malan                  Kedai                  2026-09-10  admin
--   mibo                   Jeno                   2026-09-10  admin
--   mirana                 Kirana                 2026-09-10  admin
--   omam                   Hgfff                  2026-09-10  admin
--   aaml                   Mamam                  2026-09-11  admin
--   momo                   Jama                   2026-09-11  admin
--   moo                    Hooo                   2026-09-11  admin
--   mook                   Kook                   2026-09-11  admin
--   maka                   Jom                    2026-09-12  admin
--   moko                   Khojok                 2026-09-12  admin
--   oopoo                  popo                   2026-09-12  admin
--   soon                   Mymoon                 2026-09-12  admin
--   bji                    Bhy                    2026-09-13  admin
--   wesddd                 western buchher        2026-09-13  admin

-- UPDATE public.websites
-- SET noindex = TRUE
-- WHERE status = 'published'
--   AND noindex IS DISTINCT FROM TRUE
--   AND subdomain IN ('name-1', 'name-2');


-- --------------------------------------------------------------------------
-- VERIFY (read-only)
-- --------------------------------------------------------------------------
-- SELECT count(*) AS hidden FROM public.websites WHERE noindex IS TRUE;
-- Then open one of the sites and check the response:
--   curl -sI https://gggggg.binaapp.my | grep -i x-robots-tag
--   curl -s  https://gggggg.binaapp.my | grep -o '<meta name="robots"[^>]*>'
-- and check a real site has neither:
--   curl -sI https://mayam.binaapp.my | grep -i x-robots-tag     (no output)

-- --------------------------------------------------------------------------
-- UNDO: make every site indexable again (or name the ones to restore)
-- --------------------------------------------------------------------------
-- UPDATE public.websites SET noindex = NULL WHERE noindex IS TRUE;
-- UPDATE public.websites SET noindex = NULL WHERE subdomain IN ('name-1');
