/**
 * Accessible keyboard-navigable portfolio gallery lightbox (Phase 05).
 */

export function initPortfolioLightbox() {
    const lightbox = document.querySelector('[data-lightbox]');
    const allTriggers = Array.from(document.querySelectorAll('[data-lightbox-trigger]'));
    if (!lightbox || allTriggers.length === 0) return;

    const imgEl = lightbox.querySelector('[data-lightbox-img]');
    const captionEl = lightbox.querySelector('[data-lightbox-caption]');
    const counterEl = lightbox.querySelector('[data-lightbox-counter]');
    const closeBtn = lightbox.querySelector('button[data-lightbox-close]');
    const prevBtn = lightbox.querySelector('[data-lightbox-prev]');
    const nextBtn = lightbox.querySelector('[data-lightbox-next]');
    const closeTargets = lightbox.querySelectorAll('[data-lightbox-close]');

    let activeTriggers = allTriggers;
    let currentIndex = 0;
    let lastFocused = null;

    function getVisibleTriggers() {
        const visible = allTriggers.filter((btn) => {
            const card = btn.closest('[data-portfolio-card]');
            return !card || !card.hasAttribute('hidden');
        });
        return visible.length > 0 ? visible : allTriggers;
    }

    function isOpen() {
        return !lightbox.hasAttribute('hidden');
    }

    function renderSlide(index) {
        activeTriggers = getVisibleTriggers();
        currentIndex = (index + activeTriggers.length) % activeTriggers.length;
        const trigger = activeTriggers[currentIndex];
        const src = trigger.getAttribute('data-full-src') || '';
        const alt = trigger.getAttribute('data-alt') || '';

        imgEl.setAttribute('src', src);
        imgEl.setAttribute('alt', alt);
        if (captionEl) captionEl.textContent = alt;
        if (counterEl) counterEl.textContent = `${currentIndex + 1} / ${activeTriggers.length}`;
    }

    function openForTrigger(triggerEl) {
        lastFocused = document.activeElement;
        activeTriggers = getVisibleTriggers();
        const idx = Math.max(0, activeTriggers.indexOf(triggerEl));
        renderSlide(idx);
        lightbox.removeAttribute('hidden');
        document.body.style.overflow = 'hidden';
        if (closeBtn instanceof HTMLElement) closeBtn.focus();
    }

    function close() {
        if (!isOpen()) return;
        lightbox.setAttribute('hidden', '');
        document.body.style.overflow = '';
        if (lastFocused instanceof HTMLElement) lastFocused.focus();
    }

    allTriggers.forEach((btn) => {
        btn.addEventListener('click', () => openForTrigger(btn));
    });

    closeTargets.forEach((el) => el.addEventListener('click', close));
    if (prevBtn) prevBtn.addEventListener('click', () => renderSlide(currentIndex - 1));
    if (nextBtn) nextBtn.addEventListener('click', () => renderSlide(currentIndex + 1));

    document.addEventListener('keydown', (event) => {
        if (!isOpen()) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            close();
        } else if (event.key === 'ArrowLeft') {
            event.preventDefault();
            renderSlide(currentIndex - 1);
        } else if (event.key === 'ArrowRight') {
            event.preventDefault();
            renderSlide(currentIndex + 1);
        } else if (event.key === 'Tab') {
            const controls = [closeBtn, prevBtn, nextBtn].filter(
                (el) => el instanceof HTMLElement && !el.hasAttribute('disabled')
            );
            if (controls.length === 0) return;
            const first = controls[0];
            const last = controls[controls.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
        }
    });
}
