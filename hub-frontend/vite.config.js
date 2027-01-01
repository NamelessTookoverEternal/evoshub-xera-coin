import { defineConfig } from 'vite'
import fs from 'node:fs'
import path from 'node:path'

// Dev/preview convenience: mirror the host's pretty-URL rewrites
// (/appevoxera -> /appevoxera.html, /xera -> /xera/index.html) so
// local navigation matches production. Production uses netlify.toml / vercel.json.
function prettyUrls(rootDirs) {
  const handler = (req, _res, next) => {
    const raw = (req.url || '').split('?')[0]
    if (raw !== '/' && !path.extname(raw)) {
      const clean = raw.replace(/\/$/, '')
      const candidates = [`${clean}.html`, `${clean}/index.html`]
      const hit = candidates.find((c) => rootDirs.some((d) => fs.existsSync(path.join(d, c))))
      if (hit) req.url = hit + (req.url.includes('?') ? '?' + req.url.split('?')[1] : '')
    }
    next()
  }
  return {
    name: 'evos-pretty-urls',
    configureServer(server) { server.middlewares.use(handler) },
    configurePreviewServer(server) { server.middlewares.use(handler) },
  }
}

export default defineConfig({
  root: 'src/pages',
  plugins: [prettyUrls([path.resolve('src/pages'), path.resolve('dist')])],
  publicDir: '../../public',
  build: {
    outDir: '../../dist',
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main:              'src/pages/index.html',
        home:              'src/pages/home.html',
        appEvoxera:        'src/pages/appevoxera.html',
        about:             'src/pages/about.html',
        roadmap:           'src/pages/evoxera_master_roadmap_frontend.html',
        companyWhitepaper: 'src/pages/company-whitepaper.html',
        services:          'src/pages/services.html',
        contact:           'src/pages/contact.html',
        websiteCreation:   'src/pages/website-creation.html',
        businessTools:     'src/pages/business-tools.html',
        login:             'src/pages/login.html',
        adminLogin:        'src/pages/admin-login.html',
        phasePage:         'src/pages/phasepage.html',
        xeraExchange:      'src/pages/xera-exchange.html',
        adminWebsiteChat:  'src/pages/admin-website-chat.html',
        adminXeraWallet:   'src/pages/admin-xera-wallet.html',
        xeraWallet:        'src/pages/xera-wallet.html',
        xeraTransfer:      'src/pages/xera-transfer.html',
        adminXeraKyc:      'src/pages/admin-xera-kyc.html',
        adminUpdates:      'src/pages/admin-updates.html',
        adminDefenseCore:  'src/pages/admin-defensecore.html',
        adminCentral:      'src/pages/admin-central.html',
        updates:           'src/pages/updates.html',
        founder:           'src/pages/founder.html',
        comingSoon:        'src/pages/coming-soon.html',
        notFound:          'src/pages/404.html',
        xera:               'src/pages/xera/index.html',
        xeraApp:            'src/pages/xera/app.html',
        xeraInvite:         'src/pages/xera/invite.html',
        xeraWhitepaper:     'src/pages/xera/whitepaper.html',
        xeraStats:          'src/pages/xera/stats.html',
        xeraTokenomics:     'src/pages/xera/tokenomics.html',
        xeraRoadmap:        'src/pages/xera/roadmap.html',
        xeraFaq:            'src/pages/xera/faq.html',
        xeraDisclosure:     'src/pages/xera/disclosure.html',
        hubHome:            'src/pages/hub/index.html',
        hubSettings:        'src/pages/hub/settings.html',
        hubProfile:         'src/pages/hub/profile.html',
        hubFriends:         'src/pages/hub/friends.html',
        hubChat:            'src/pages/hub/chat.html',
        integrated:         'src/pages/integrated.html',
        policy:             'src/pages/policy.html',
        terms:              'src/pages/terms.html',
        privacy:            'src/pages/privacy.html',
      }
    }
  }
})
