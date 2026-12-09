import { SUPPORTED_LANGUAGES, SUPPORTED_STATES, UI_TRANSLATIONS } from '../i18n.js';
import { getState, setState } from '../state.js';
import { api } from '../api.js';
import { escapeHtml, iconSvg, safeUrl } from '../utils/dom.js';

let landingPortalSeq = 0;

export async function loadLandingPortals() {
  const st = getState();
  const filter = st.landingPortalStateFilter;
  const queryState =
    filter === 'Central Government / Not Sure' ? 'Central Government' : filter;

  const seq = ++landingPortalSeq;
  setState({ landingPortalsLoading: true });
  try {
    const res = await api.listOfficialSources(queryState);
    if (seq !== landingPortalSeq) return; // a newer filter was picked; drop this reply
    setState({
      landingPortals: (res.sources || []).slice(0, 6),
      landingPortalsLoading: false,
    });
  } catch {
    if (seq !== landingPortalSeq) return;
    setState({ landingPortals: [], landingPortalsLoading: false });
  }
}

export function renderLandingPage(container, handlers) {
  const st = getState();
  const t = UI_TRANSLATIONS[st.language] || UI_TRANSLATIONS.English;

  const featureCards = [
    { num: '01', title: t.feature1Title, desc: t.feature1Desc, icon: 'file-search', dark: true },
    { num: '02', title: t.feature2Title, desc: t.feature2Desc, icon: 'sparkles', dark: false },
    { num: '03', title: t.feature3Title, desc: t.feature3Desc, icon: 'volume', dark: true },
    { num: '04', title: t.feature4Title, desc: t.feature4Desc, icon: 'calendar-clock', dark: false },
    { num: '05', title: t.feature5Title, desc: t.feature5Desc, icon: 'bell-ring', dark: true },
    { num: '06', title: t.feature6Title, desc: t.feature6Desc, icon: 'shield-check', dark: false },
    { num: '07', title: t.feature7Title, desc: t.feature7Desc, icon: 'languages', dark: true },
  ];

  container.innerHTML = `
    <div class="min-h-screen bg-[#FBF6E6] text-[#152922]">
      <!-- Top Bar & Forest Green Hero -->
      <div class="bg-[#0A5C44] text-white">
        <header class="max-w-7xl mx-auto px-6 py-5 flex items-center justify-between gap-8">
          <a
            href="#top"
            class="font-display text-xl sm:text-2xl font-extrabold tracking-tight text-white whitespace-nowrap shrink-0 flex items-center gap-2"
          >
            <span class="inline-flex w-8 h-8 rounded-lg bg-[#FFD233] text-[#152922] items-center justify-center text-sm font-black">
              N
            </span>
            <span>${escapeHtml(t.brandName)}</span>
          </a>

          <nav class="hidden md:flex items-center gap-7 text-sm font-medium text-[#E3F1EB]">
            <a href="#how-it-works" class="hover:text-white transition-colors whitespace-nowrap shrink-0">${escapeHtml(t.navHowItWorks)}</a>
            <a href="#features" class="hover:text-white transition-colors whitespace-nowrap shrink-0">${escapeHtml(t.navFeatures)}</a>
            <a href="#portals" class="hover:text-white transition-colors whitespace-nowrap shrink-0">${escapeHtml(t.navPortals)}</a>
            <a href="#languages" class="hover:text-white transition-colors whitespace-nowrap shrink-0">${escapeHtml(t.navLanguages)}</a>
          </nav>

          <div class="flex items-center gap-3 shrink-0">
            <button
              type="button"
              data-action="nav-signup"
              class="px-5 py-2.5 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-sm font-semibold transition-colors whitespace-nowrap shrink-0"
            >
              ${escapeHtml(t.createAccountBtn)}
            </button>
          </div>
        </header>

        <section id="top" class="max-w-7xl mx-auto px-6 pt-8 pb-16 lg:pt-12 lg:pb-20">
          <!-- 5-Language Selector Pills -->
          <div id="languages" class="flex flex-wrap items-center justify-center gap-2 mb-8">
            <span class="inline-flex items-center gap-1.5 text-xs font-medium text-[#C8E3D6] mr-1">
              ${iconSvg('globe', 'w-3.5 h-3.5 text-[#FFD233]')}
              ${escapeHtml(t.navLanguages)}:
            </span>
            ${SUPPORTED_LANGUAGES.map(
              (lang) => `
              <button
                type="button"
                data-action="set-lang"
                data-lang="${escapeHtml(lang)}"
                class="px-3.5 py-1.5 rounded-full text-xs font-semibold transition-colors whitespace-nowrap shrink-0 ${
                  st.language === lang
                    ? 'bg-[#FFD233] text-[#152922]'
                    : 'bg-white/10 text-white hover:bg-white/20'
                }"
              >
                ${escapeHtml(t.languageNames[lang])}
              </button>
            `
            ).join('')}
          </div>

          <div class="max-w-4xl mx-auto text-center space-y-6">
            <h1 class="font-display text-4xl sm:text-5xl lg:text-6xl font-extrabold tracking-tight leading-[1.08] text-balance text-white">
              ${escapeHtml(t.heroTitle)}
            </h1>
            <div class="w-40 h-1.5 bg-[#FFD233] rounded-full mx-auto"></div>
            <p class="text-base sm:text-lg text-[#D7ECE2] max-w-2xl mx-auto leading-relaxed">
              ${escapeHtml(t.heroSubtitle)}
            </p>

            <div class="flex flex-wrap items-center justify-center gap-4 pt-2">
              <button
                type="button"
                data-action="nav-signup"
                class="inline-flex items-center gap-2 px-7 py-3.5 rounded-full bg-[#F25438] hover:bg-[#dc4327] text-white text-sm sm:text-base font-bold transition-colors whitespace-nowrap shrink-0"
              >
                ${escapeHtml(t.createAccountBtn)}
                ${iconSvg('arrow-right', 'w-4 h-4')}
              </button>
              <button
                type="button"
                data-action="nav-login"
                class="inline-flex items-center gap-2 px-7 py-3.5 rounded-full bg-[#FFD233] hover:bg-[#f2c422] text-[#152922] text-sm sm:text-base font-bold transition-colors whitespace-nowrap shrink-0"
              >
                ${escapeHtml(t.loginBtn)}
              </button>
            </div>
          </div>

          <!-- 3 Visual Preview Cards -->
          <div class="mt-12 grid grid-cols-1 md:grid-cols-3 gap-5 max-w-5xl mx-auto items-stretch">
            <div class="rounded-3xl bg-[#FBF6E6] text-[#152922] p-6 flex flex-col justify-between border-4 border-white/20">
              <div>
                <p class="text-xs font-semibold text-[#0A5C44]">${escapeHtml(t.previewCard1Tag)}</p>
                <h3 class="font-display text-lg font-bold mt-1">${escapeHtml(t.previewCard1Title)}</h3>
                <p class="text-xs text-[#4B6159] mt-2 leading-relaxed">${escapeHtml(t.previewCard1Desc)}</p>
              </div>
              <div class="mt-4 pt-3 border-t border-[#152922]/10 flex items-center justify-between text-xs font-mono-tabular">
                <span>${escapeHtml(t.previewCard1Left)}</span>
                <span class="font-bold text-[#F25438]">${escapeHtml(t.previewCard1Right)}</span>
              </div>
            </div>

            <div class="rounded-3xl bg-[#FFD233] text-[#152922] p-6 flex flex-col justify-between md:-translate-y-3 border-4 border-white/30">
              <div>
                <p class="text-xs font-bold text-[#0A5C44]">${escapeHtml(t.previewCard2Tag)}</p>
                <h3 class="font-display text-xl font-extrabold mt-1">${escapeHtml(t.previewCard2Title)}</h3>
                <p class="text-xs text-[#152922]/85 mt-2 leading-relaxed">${escapeHtml(t.previewCard2Desc)}</p>
              </div>
              <div class="mt-4 pt-3 border-t border-[#152922]/15 flex items-center justify-between text-xs font-semibold">
                <span>${escapeHtml(t.previewCard2Left)}</span>
                <span>${escapeHtml(t.previewCard2Right)}</span>
              </div>
            </div>

            <div class="rounded-3xl bg-[#FBF6E6] text-[#152922] p-6 flex flex-col justify-between border-4 border-white/20">
              <div>
                <p class="text-xs font-semibold text-[#F25438]">${escapeHtml(t.previewCard3Tag)}</p>
                <h3 class="font-display text-lg font-bold mt-1">${escapeHtml(t.previewCard3Title)}</h3>
                <p class="text-xs text-[#4B6159] mt-2 leading-relaxed">${escapeHtml(t.previewCard3Desc)}</p>
              </div>
              <div class="mt-4 pt-3 border-t border-[#152922]/10 flex items-center justify-between text-xs font-semibold text-[#0A5C44]">
                <span>${escapeHtml(t.previewCard3Left)}</span>
                <span>${escapeHtml(t.previewCard3Right)}</span>
              </div>
            </div>
          </div>
        </section>

        <!-- Organic Cream Wave Divider -->
        <div class="w-full overflow-hidden leading-none">
          <svg viewBox="0 0 1440 56" class="w-full h-10 sm:h-14 fill-[#FBF6E6]" preserveAspectRatio="none">
            <path d="M0,32 C180,64 360,0 540,32 C720,64 900,0 1080,32 C1260,64 1350,24 1440,32 L1440,56 L0,56 Z" />
          </svg>
        </div>
      </div>

      <!-- 4-Column Trust Metrics Strip -->
      <section class="max-w-6xl mx-auto px-6 py-10 border-b border-[#152922]/10">
        <div class="grid grid-cols-2 md:grid-cols-4 gap-8 text-center">
          <div>
            <p class="font-display text-3xl sm:text-4xl font-extrabold text-[#152922] tabular-nums">5</p>
            <p class="text-xs sm:text-sm text-[#4B6159] mt-1">${escapeHtml(t.trustLangs)}</p>
          </div>
          <div>
            <p class="font-display text-3xl sm:text-4xl font-extrabold text-[#152922] tabular-nums">4 + 1</p>
            <p class="text-xs sm:text-sm text-[#4B6159] mt-1">${escapeHtml(t.trustStates)}</p>
          </div>
          <div>
            <p class="font-display text-3xl sm:text-4xl font-extrabold text-[#152922] tabular-nums">11</p>
            <p class="text-xs sm:text-sm text-[#4B6159] mt-1">${escapeHtml(t.trustAnalysis)}</p>
          </div>
          <div>
            <p class="font-display text-3xl sm:text-4xl font-extrabold text-[#0A5C44] tabular-nums">0%</p>
            <p class="text-xs sm:text-sm text-[#4B6159] mt-1">${escapeHtml(t.trustPrivacy)}</p>
          </div>
        </div>
      </section>

      <!-- Three-Step Workflow -->
      <section id="how-it-works" class="max-w-7xl mx-auto px-6 py-16">
        <div class="max-w-2xl mb-10">
          <h2 class="font-display text-3xl sm:text-4xl font-extrabold text-[#152922] text-balance">
            ${escapeHtml(t.workflowTitle)}
          </h2>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-3 gap-6">
          <div class="rounded-3xl bg-white border border-[#152922]/10 p-7 space-y-3">
            <span class="inline-flex w-10 h-10 rounded-2xl bg-[#0A5C44] text-white font-display font-bold items-center justify-center">01</span>
            <h3 class="font-display text-xl font-bold text-[#152922]">${escapeHtml(t.workflowStep1Title)}</h3>
            <p class="text-sm text-[#4B6159] leading-relaxed">${escapeHtml(t.workflowStep1Desc)}</p>
          </div>

          <div class="rounded-3xl bg-white border border-[#152922]/10 p-7 space-y-3">
            <span class="inline-flex w-10 h-10 rounded-2xl bg-[#F25438] text-white font-display font-bold items-center justify-center">02</span>
            <h3 class="font-display text-xl font-bold text-[#152922]">${escapeHtml(t.workflowStep2Title)}</h3>
            <p class="text-sm text-[#4B6159] leading-relaxed">${escapeHtml(t.workflowStep2Desc)}</p>
          </div>

          <div class="rounded-3xl bg-white border border-[#152922]/10 p-7 space-y-3">
            <span class="inline-flex w-10 h-10 rounded-2xl bg-[#FFD233] text-[#152922] font-display font-bold items-center justify-center">03</span>
            <h3 class="font-display text-xl font-bold text-[#152922]">${escapeHtml(t.workflowStep3Title)}</h3>
            <p class="text-sm text-[#4B6159] leading-relaxed">${escapeHtml(t.workflowStep3Desc)}</p>
          </div>
        </div>
      </section>

      <!-- 7 Feature Cards -->
      <section id="features" class="max-w-7xl mx-auto px-6 py-12">
        <div class="max-w-2xl mb-10 space-y-2">
          <h2 class="font-display text-3xl sm:text-4xl font-extrabold text-[#152922] text-balance">
            ${escapeHtml(t.featuresTitle)}
          </h2>
          <p class="text-base text-[#4B6159]">${escapeHtml(t.featuresSubtitle)}</p>
        </div>

        <div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
          ${featureCards
            .map(
              (card) => `
            <div class="rounded-3xl p-7 flex flex-col justify-between transition-transform duration-200 hover:-translate-y-0.5 ${
              card.dark
                ? 'bg-[#0A5C44] text-white'
                : 'bg-white text-[#152922] border border-[#152922]/12'
            }">
              <div class="space-y-4">
                <div class="flex items-center justify-between">
                  <div class="w-11 h-11 rounded-2xl flex items-center justify-center ${
                    card.dark ? 'bg-[#FFD233] text-[#152922]' : 'bg-[#FBF6E6] text-[#0A5C44]'
                  }">
                    ${iconSvg(card.icon, 'w-5 h-5')}
                  </div>
                  <span class="font-mono-tabular text-xs font-bold ${
                    card.dark ? 'text-[#C8E3D6]' : 'text-[#4B6159]'
                  }">
                    ${escapeHtml(card.num)}
                  </span>
                </div>
                <h3 class="font-display text-xl font-bold">${escapeHtml(card.title)}</h3>
                <p class="text-sm leading-relaxed ${
                  card.dark ? 'text-[#DCEFE6]' : 'text-[#4B6159]'
                }">
                  ${escapeHtml(card.desc)}
                </p>
              </div>
            </div>
          `
            )
            .join('')}
        </div>
      </section>

      <!-- Verified Official Portals Preview -->
      <section id="portals" class="max-w-7xl mx-auto px-6 py-16">
        <div class="flex flex-col lg:flex-row lg:items-end lg:justify-between gap-4 mb-8">
          <div class="max-w-2xl space-y-2">
            <h2 class="font-display text-3xl sm:text-4xl font-extrabold text-[#152922]">
              ${escapeHtml(t.portalsSectionTitle)}
            </h2>
            <p class="text-sm sm:text-base text-[#4B6159]">${escapeHtml(t.portalsSectionDesc)}</p>
          </div>
          <div class="flex flex-wrap gap-2">
            ${SUPPORTED_STATES.map(
              (stateOpt) => `
              <button
                type="button"
                data-action="landing-portal-filter"
                data-state="${escapeHtml(stateOpt)}"
                class="px-4 py-2 rounded-full text-xs font-semibold transition-colors whitespace-nowrap shrink-0 ${
                  st.landingPortalStateFilter === stateOpt
                    ? 'bg-[#0A5C44] text-white'
                    : 'bg-white border border-[#152922]/15 text-[#152922] hover:bg-[#F4EDD8]'
                }"
              >
                ${escapeHtml(t.stateNames[stateOpt])}
              </button>
            `
            ).join('')}
          </div>
        </div>

        ${
          st.landingPortalsLoading
            ? `<p class="text-sm text-[#4B6159]">${escapeHtml(t.loadingText)}</p>`
            : `<div class="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-5">
              ${
                st.landingPortals.length === 0
                  ? `<p class="text-sm text-[#4B6159] col-span-full">Connect to the NagrikAI FastAPI backend to browse verified official portals.</p>`
                  : st.landingPortals
                      .map(
                        (p) => `
                    <div class="rounded-3xl bg-white border border-[#152922]/12 p-6 flex flex-col justify-between gap-4">
                      <div class="space-y-1.5">
                        <p class="text-xs font-semibold text-[#0A5C44]">
                          ${escapeHtml(p.state)} · ${escapeHtml(p.source_type)}
                        </p>
                        <h3 class="font-display text-lg font-bold text-[#152922]">
                          ${escapeHtml(p.website_name)}
                        </h3>
                        <p class="text-xs text-[#4B6159]">${escapeHtml(p.department_name)}</p>
                        <p class="text-xs text-[#152922] leading-relaxed pt-1">
                          ${escapeHtml(p.service_description)}
                        </p>
                      </div>
                      <div class="pt-3 border-t border-[#152922]/10 flex items-center justify-between gap-2">
                        <span class="text-xs font-mono-tabular text-[#4B6159] truncate">
                          ${escapeHtml(p.official_domain)}
                        </span>
                        <a
                          href="${safeUrl(p.verified_url)}"
                          target="_blank"
                          rel="noopener noreferrer"
                          class="inline-flex items-center gap-1 text-xs font-bold text-[#F25438] hover:underline whitespace-nowrap shrink-0"
                        >
                          ${escapeHtml(t.openPortalBtn)}
                          ${iconSvg('external-link', 'w-3.5 h-3.5')}
                        </a>
                      </div>
                    </div>
                  `
                      )
                      .join('')
              }
            </div>`
        }
      </section>

      <!-- Coral-Orange CTA Band -->
      <section class="max-w-7xl mx-auto px-6 pb-16">
        <div class="rounded-[2rem] bg-[#F25438] text-white p-8 sm:p-12 lg:p-14 flex flex-col lg:flex-row lg:items-center lg:justify-between gap-8">
          <div class="max-w-2xl space-y-3">
            <h2 class="font-display text-3xl sm:text-4xl font-extrabold text-balance">
              ${escapeHtml(t.ctaBannerTitle)}
            </h2>
            <p class="text-base text-white/90 leading-relaxed">${escapeHtml(t.ctaBannerSubtitle)}</p>
          </div>
          <div class="flex flex-wrap items-center gap-4 shrink-0">
            <button
              type="button"
              data-action="nav-signup"
              class="px-7 py-3.5 rounded-full bg-[#FFD233] hover:bg-[#f2c422] text-[#152922] text-sm sm:text-base font-bold transition-colors whitespace-nowrap shrink-0"
            >
              ${escapeHtml(t.createAccountBtn)}
            </button>
            <button
              type="button"
              data-action="nav-login"
              class="px-7 py-3.5 rounded-full bg-[#0A5C44] hover:bg-[#074734] text-white text-sm sm:text-base font-bold transition-colors whitespace-nowrap shrink-0"
            >
              ${escapeHtml(t.loginBtn)}
            </button>
          </div>
        </div>
      </section>

      <!-- Deep Forest Green Footer -->
      <footer class="bg-[#0A5C44] text-white pt-14 pb-10">
        <div class="max-w-7xl mx-auto px-6 space-y-10">
          <div class="font-display text-5xl sm:text-7xl font-extrabold tracking-tight text-white">
            Nagrik<span class="text-[#FFD233]">AI</span>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-8 pt-6 border-t border-white/15 text-sm">
            <div class="space-y-2">
              <p class="font-bold text-[#FFD233]">${escapeHtml(t.footerCol1Title)}</p>
              <p class="text-[#C8E3D6] text-xs leading-relaxed">${escapeHtml(t.footerCol1Desc)}</p>
            </div>
            <div class="space-y-2">
              <p class="font-bold text-[#FFD233]">${escapeHtml(t.footerCol2Title)}</p>
              <ul class="space-y-1 text-xs text-[#C8E3D6]">
                ${SUPPORTED_STATES.map((s) => `<li>${escapeHtml(t.stateNames[s])}</li>`).join('')}
              </ul>
            </div>
            <div class="space-y-2">
              <p class="font-bold text-[#FFD233]">${escapeHtml(t.footerCol3Title)}</p>
              <ul class="space-y-1 text-xs text-[#C8E3D6]">
                ${SUPPORTED_LANGUAGES.map((l) => `<li>${escapeHtml(t.languageNames[l])}</li>`).join('')}
              </ul>
            </div>
            <div class="space-y-2">
              <p class="font-bold text-[#FFD233]">${escapeHtml(t.footerCol4Title)}</p>
              <p class="text-[#C8E3D6] text-xs leading-relaxed">${escapeHtml(t.footerCol4Desc)}</p>
            </div>
          </div>

          <div class="pt-6 border-t border-white/15 flex flex-col sm:flex-row items-center justify-between gap-4 text-xs text-[#C8E3D6]">
            <span>${escapeHtml(t.footerCopyright)}</span>
            <span>${escapeHtml(t.footerDisclaimer)}</span>
          </div>
        </div>
      </footer>
    </div>
  `;

  container.querySelectorAll('[data-action="nav-signup"]').forEach((el) => {
    el.addEventListener('click', () => handlers.onNavigateAuth('signup'));
  });
  container.querySelectorAll('[data-action="nav-login"]').forEach((el) => {
    el.addEventListener('click', () => handlers.onNavigateAuth('login'));
  });
  container.querySelectorAll('[data-action="set-lang"]').forEach((el) => {
    el.addEventListener('click', () => handlers.onChangeLanguage(el.dataset.lang));
  });
  container.querySelectorAll('[data-action="landing-portal-filter"]').forEach((el) => {
    el.addEventListener('click', () => {
      setState({ landingPortalStateFilter: el.dataset.state }, false);
      void loadLandingPortals();
    });
  });
}
