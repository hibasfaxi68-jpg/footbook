/* FootBook — night-match goal film.
   Autoplays the pre-rendered MP4 (static/video/goal-film.mp4, muted, looped)
   and steps the four story beats as the film plays. No WebGL and no 3D models. */
(() => {
  const section = document.getElementById('goal-story');
  const video = document.getElementById('goal-film');
  if (!section || !video) return;

  const title = document.getElementById('goal-story-title');
  const caption = document.getElementById('goal-story-caption');
  const count = document.getElementById('goal-story-count');
  const progress = document.getElementById('goal-story-progress-fill');
  const finish = document.getElementById('goal-finish');
  const loading = document.getElementById('goal-film-loading');
  const beatEls = Array.from(document.querySelectorAll('[data-beat]'));
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');

  const stories = {
    en: [
      ['Every great goal<br><em>starts with a pass.</em>', 'One touch to open the space. One teammate ready to move.'],
      ['Find the space.<br><em>Trust your team.</em>', 'The ball moves forward. The defence is pulled out of shape.'],
      ['One final run.<br><em>One clear chance.</em>', 'The striker reaches the edge of the box. The shot is on.'],
      ['Make the moment<br><em>count.</em>', 'A clean finish. The net moves. The whole team celebrates.']
    ],
    fr: [
      ['Chaque but<br><em>commence par une passe.</em>', 'Une touche pour ouvrir l’espace. Un coéquipier prêt à avancer.'],
      ['Trouver l’espace.<br><em>Faire confiance à l’équipe.</em>', 'Le ballon progresse et la défense se désorganise.'],
      ['Une dernière course.<br><em>Une occasion nette.</em>', 'L’attaquant arrive aux abords de la surface. Le tir est possible.'],
      ['Faites de cet instant<br><em>un moment inoubliable.</em>', 'Une frappe précise. Le filet tremble. Toute l’équipe célèbre.']
    ],
    ar: [
      ['كل هدف رائع<br><em>يبدأ بتمريرة.</em>', 'لمسة تفتح المساحة، وزميل مستعد للتقدم.'],
      ['ابحث عن المساحة.<br><em>ثق بفريقك.</em>', 'تتقدم الكرة ويتغير تمركز الدفاع.'],
      ['انطلاقة أخيرة<br><em>فرصة واضحة.</em>', 'يصل المهاجم إلى مشارف منطقة الجزاء.'],
      ['اجعل اللحظة<br><em>لا تُنسى.</em>', 'تسديدة دقيقة. تهتز الشبكة ويحتفل الفريق.']
    ]
  };

  let language = document.documentElement.dataset.language || 'en';
  let frame = -1, raf = 0, filmReady = false, visible = true;

  const header = document.querySelector('.site-header');
  const setHeaderOffset = () => {
    if (header) section.style.setProperty('--goal-sticky-top', `${Math.round(header.getBoundingClientRect().height)}px`);
  };
  setHeaderOffset();
  if ('ResizeObserver' in window && header) new ResizeObserver(setHeaderOffset).observe(header);

  // ── Story copy follows the playhead ───────────────────────────────────────
  function storyProgress() {
    const duration = video.duration;
    if (!filmReady || !isFinite(duration) || duration <= 0) return 0;
    return Math.min(1, Math.max(0, video.currentTime / duration));
  }
  function update() {
    const p = storyProgress();
    const cuts = [0, 0.28, 0.58, 0.86];
    let next = 0;
    for (let i = cuts.length - 1; i >= 0; i--) if (p >= cuts[i]) { next = i; break; }
    if (next !== frame) {
      frame = next;
      const words = (stories[language] || stories.en)[frame];
      if (title) title.innerHTML = words[0];
      if (caption) caption.textContent = words[1];
      if (count) count.textContent = String(frame + 1).padStart(2, '0');
      beatEls.forEach(el => el.classList.toggle('is-active', Number(el.dataset.beat) === frame));
    }
    if (progress) progress.style.transform = `scaleX(${p})`;
    section.classList.toggle('is-goal', p > 0.91);
    finish?.setAttribute('aria-hidden', String(p < 0.91));
  }
  function tick() {
    raf = 0;
    update();
    if (visible && !document.hidden && !video.paused && !reducedMotion.matches) raf = requestAnimationFrame(tick);
  }
  function startLoop() {
    if (!raf && visible && !document.hidden) { update(); raf = requestAnimationFrame(tick); }
  }

  // ── Playback ──────────────────────────────────────────────────────────────
  function playFilm() {
    if (!filmReady || reducedMotion.matches || !visible || document.hidden) return;
    const play = video.play();
    if (play && play.catch) play.catch(() => { /* autoplay blocked: the poster stays */ });
  }
  function stopFilm() {
    if (!video.paused) video.pause();
  }
  function onReady() {
    filmReady = true;
    if (loading) loading.classList.add('is-hidden');
    update();
    if (reducedMotion.matches) stopFilm();
    else { playFilm(); startLoop(); }
  }
  video.addEventListener('loadeddata', onReady);
  video.addEventListener('play', startLoop);
  video.addEventListener('pause', update);
  video.addEventListener('seeked', update);
  video.addEventListener('error', () => {
    if (loading) {
      loading.textContent = 'FILM UNAVAILABLE — PLEASE RELOAD THE PAGE';
      loading.classList.remove('is-hidden');
    }
  });
  if (video.readyState >= 2) onReady();
  // If a phone blocks autoplay, the first touch starts the film.
  window.addEventListener('pointerdown', playFilm, { once: true, passive: true });

  window.addEventListener('footbook:languagechange', event => {
    language = event.detail?.lang || 'en';
    frame = -1;
    update();
  });
  reducedMotion.addEventListener?.('change', () => {
    if (reducedMotion.matches) { stopFilm(); update(); }
    else { playFilm(); startLoop(); }
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopFilm();
    else { playFilm(); startLoop(); update(); }
  });
  if ('IntersectionObserver' in window) {
    new IntersectionObserver(entries => {
      visible = entries[0].isIntersecting;
      if (visible) { playFilm(); startLoop(); }
      else stopFilm();
    }, { rootMargin: '120px' }).observe(section);
  }

  update();
})();
