/**
 * Samarth Graphics — Core Frontend Interactions (Phase 04 + Phase 05)
 * Accessible mobile drawer, alert dismissal, public form submission lock,
 * upload preview list, and portfolio lightbox integration.
 */

import { initPortfolioLightbox } from './lightbox.js';
import { initVideoPlaybackManager, prepareLazyEmbedUrl } from './video_manager.js';

const DESKTOP_BREAKPOINT_PX = 1024;

function getFocusableElements(container) {
    if (!container) return [];
    const selector = [
        'a[href]',
        'button:not([disabled])',
        'input:not([disabled])',
        'select:not([disabled])',
        'textarea:not([disabled])',
        '[tabindex]:not([tabindex="-1"])',
    ].join(', ');
    return Array.from(container.querySelectorAll(selector)).filter(
        (el) => !el.hasAttribute('hidden') && el.offsetParent !== null
    );
}

function initMobileDrawer() {
    const openBtn = document.querySelector('[data-menu-open]');
    const drawer = document.querySelector('[data-mobile-drawer]');
    if (!openBtn || !drawer) return;

    const closeBtns = drawer.querySelectorAll('[data-menu-close]');
    const navLinks = drawer.querySelectorAll('.mobile-drawer__link');
    const panel = drawer.querySelector('.mobile-drawer__panel');
    if (!panel) return;

    const DRAWER_TRANSITION_FALLBACK_MS = 320;
    let lastFocusedBeforeOpen = null;
    let closeTimeoutId = null;
    let isClosing = false;

    function isOpen() {
        return !drawer.hasAttribute('hidden') && !isClosing;
    }

    function lockScroll() {
        document.documentElement.classList.add('has-mobile-drawer-open');
    }

    function unlockScroll() {
        document.documentElement.classList.remove('has-mobile-drawer-open');
    }

    function clearPendingClose() {
        if (closeTimeoutId !== null) {
            window.clearTimeout(closeTimeoutId);
            closeTimeoutId = null;
        }
        panel.removeEventListener('transitionend', handleCloseTransitionEnd);
        isClosing = false;
    }

    function finishClose() {
        clearPendingClose();
        drawer.classList.remove('is-open');
        drawer.setAttribute('hidden', '');
    }

    function handleCloseTransitionEnd(event) {
        if (event.target !== panel || event.propertyName !== 'transform') return;
        finishClose();
    }

    function openDrawer() {
        if (isOpen()) return;
        clearPendingClose();
        lastFocusedBeforeOpen = document.activeElement;
        drawer.removeAttribute('hidden');
        openBtn.setAttribute('aria-expanded', 'true');
        lockScroll();

        // Commit initial off-screen state before adding .is-open so CSS slide-in animates smoothly.
        void panel.offsetWidth;
        window.requestAnimationFrame(() => {
            if (drawer.hasAttribute('hidden') || isClosing) return;
            drawer.classList.add('is-open');
        });

        const focusables = getFocusableElements(panel);
        if (focusables.length > 0) {
            focusables[0].focus({ preventScroll: true });
        }
    }

    function closeDrawer({ restoreFocus = true, immediate = false } = {}) {
        if (drawer.hasAttribute('hidden')) return;
        if (isClosing && !immediate) return;
        clearPendingClose();
        openBtn.setAttribute('aria-expanded', 'false');
        unlockScroll();

        if (restoreFocus && lastFocusedBeforeOpen instanceof HTMLElement) {
            lastFocusedBeforeOpen.focus({ preventScroll: true });
        }

        const prefersReducedMotion =
            typeof window.matchMedia === 'function' &&
            window.matchMedia('(prefers-reduced-motion: reduce)').matches;

        if (immediate || prefersReducedMotion) {
            finishClose();
            return;
        }

        isClosing = true;
        drawer.classList.remove('is-open');
        panel.addEventListener('transitionend', handleCloseTransitionEnd);
        closeTimeoutId = window.setTimeout(finishClose, DRAWER_TRANSITION_FALLBACK_MS);
    }

    openBtn.addEventListener('click', openDrawer);
    closeBtns.forEach((btn) => {
        btn.addEventListener('click', () => closeDrawer({ restoreFocus: true }));
    });

    navLinks.forEach((link) => {
        link.addEventListener('click', () => {
            closeDrawer({ restoreFocus: false });
        });
    });

    drawer.addEventListener('click', (event) => {
        if (!isOpen()) return;
        if (!panel.contains(event.target)) {
            closeDrawer({ restoreFocus: true });
        }
    });

    drawer.addEventListener(
        'wheel',
        (event) => {
            if (!isOpen()) return;
            if (!panel.contains(event.target) || panel.scrollHeight <= panel.clientHeight) {
                event.preventDefault();
            }
        },
        { passive: false }
    );

    drawer.addEventListener(
        'touchmove',
        (event) => {
            if (!isOpen()) return;
            if (!panel.contains(event.target) || panel.scrollHeight <= panel.clientHeight) {
                event.preventDefault();
            }
        },
        { passive: false }
    );

    document.addEventListener('keydown', (event) => {
        if (!isOpen()) return;
        if (event.key === 'Escape') {
            event.preventDefault();
            closeDrawer({ restoreFocus: true });
            return;
        }
        if (event.key !== 'Tab') return;

        const focusables = getFocusableElements(panel);
        if (focusables.length === 0) return;

        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && (document.activeElement === first || !panel.contains(document.activeElement))) {
            event.preventDefault();
            last.focus();
        } else if (!event.shiftKey && (document.activeElement === last || !panel.contains(document.activeElement))) {
            event.preventDefault();
            first.focus();
        }
    });

    window.addEventListener('resize', () => {
        if (window.innerWidth >= DESKTOP_BREAKPOINT_PX && !drawer.hasAttribute('hidden')) {
            closeDrawer({ restoreFocus: false, immediate: true });
        }
    });

    window.addEventListener('pageshow', (event) => {
        if (event.persisted || !drawer.hasAttribute('hidden')) {
            openBtn.setAttribute('aria-expanded', 'false');
            unlockScroll();
            finishClose();
        }
    });
}

function initDismissibleAlerts() {
    document.addEventListener('click', (event) => {
        const trigger = event.target.closest('[data-alert-dismiss]');
        if (!trigger) return;
        const alertBox = trigger.closest('.alert');
        if (alertBox) {
            alertBox.setAttribute('hidden', '');
        }
    });
}

function initPublicSubmitGuard() {
    const forms = document.querySelectorAll('[data-public-enquiry-form]');
    forms.forEach((form) => {
        form.addEventListener('submit', () => {
            const submitBtn = form.querySelector('button[type="submit"]');
            if (submitBtn && !submitBtn.disabled) {
                submitBtn.setAttribute('aria-busy', 'true');
                submitBtn.disabled = true;
            }
        });
    });
}

function initUploadPreview() {
    const input = document.querySelector('[data-file-input]');
    const previewList = document.querySelector('[data-file-preview]');
    if (!input || !previewList) return;

    input.addEventListener('change', () => {
        previewList.innerHTML = '';
        const files = Array.from(input.files || []);
        files.forEach((file) => {
            const li = document.createElement('li');
            const sizeKb = Math.max(1, Math.round(file.size / 1024));
            li.textContent = `${file.name} (${sizeKb} KB)`;
            previewList.appendChild(li);
        });
    });
}

function initPortfolioFilters() {
    const bar = document.querySelector('[data-portfolio-filter-bar]');
    const grid = document.querySelector('[data-portfolio-grid]');
    if (!bar || !grid) return;

    const buttons = Array.from(bar.querySelectorAll('[data-portfolio-filter]'));
    const cards = Array.from(grid.querySelectorAll('[data-portfolio-card]'));
    if (buttons.length === 0 || cards.length === 0) return;

    buttons.forEach((btn) => {
        btn.addEventListener('click', () => {
            const selected = (btn.getAttribute('data-portfolio-filter') || 'all').toLowerCase();
            buttons.forEach((b) => {
                const isSelected = b === btn;
                b.classList.toggle('filter-pill--active', isSelected);
                b.setAttribute('aria-pressed', isSelected ? 'true' : 'false');
            });
            cards.forEach((card) => {
                const cat = (card.getAttribute('data-category') || '').toLowerCase();
                if (selected === 'all' || cat === selected) {
                    card.removeAttribute('hidden');
                } else {
                    card.setAttribute('hidden', '');
                }
            });
        });
    });
}

function initVideoEmbeds(videoManager) {
    const hideTileCaption = (container) => {
        const frame = container.closest('.video-tile__frame');
        const caption = frame && frame.querySelector('.video-tile__caption');
        if (caption) {
            caption.hidden = true;
        }
        const workVideoCard = container.closest('.work-video-card');
        if (workVideoCard) {
            workVideoCard.classList.add('is-embed-active');
        }
    };

    document.addEventListener('click', (event) => {
        const workToggle = event.target.closest('[data-work-video-toggle]');
        if (workToggle) {
            event.preventDefault();
            event.stopPropagation();
            const card = workToggle.closest('.work-video-card');
            const video = card && card.querySelector('video.work-video-player');
            if (!video) return;

            if (video.paused || video.ended) {
                if (videoManager) {
                    videoManager.pauseAllExcept(video);
                }
                const playPromise = video.play();
                if (playPromise && typeof playPromise.catch === 'function') {
                    playPromise.catch(() => {});
                }
            } else {
                video.pause();
            }
            return;
        }

        let embedTrigger = event.target.closest('[data-video-load]');
        let fileTrigger = event.target.closest('[data-video-file-load]');

        // Allow mobile & desktop visitors to tap anywhere on a lazy-load video thumbnail box to start playback.
        if (!embedTrigger && !fileTrigger && !event.target.closest('a, button, video, iframe')) {
            const lazyBox = event.target.closest('.video-lazy-box, .video-embed-box, .work-video-embed');
            if (lazyBox) {
                embedTrigger = lazyBox.querySelector('[data-video-load]');
                fileTrigger = lazyBox.querySelector('[data-video-file-load]');
            }
        }

        if (embedTrigger) {
            const container = embedTrigger.closest('[data-video-embed-url]');
            if (!container) return;

            const embedUrl = container.getAttribute('data-video-embed-url');
            if (!embedUrl || !embedUrl.startsWith('https://')) return;

            const title = container.getAttribute('data-video-title') || 'Video player';
            const iframe = document.createElement('iframe');
            iframe.className = 'video-card__iframe';
            iframe.src = prepareLazyEmbedUrl(embedUrl);
            iframe.title = title;
            iframe.setAttribute(
                'allow',
                'accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture'
            );
            iframe.setAttribute('allowfullscreen', '');

            if (videoManager) {
                videoManager.registerIframe(iframe);
                videoManager.handleEmbedPlay(iframe);
            }

            hideTileCaption(container);
            container.innerHTML = '';
            container.appendChild(iframe);
            return;
        }

        if (fileTrigger) {
            const container = fileTrigger.closest('[data-video-src]');
            if (!container) return;

            const videoSrc = (container.getAttribute('data-video-src') || '').trim();
            const isValidSrc =
                (videoSrc.startsWith('/') && !videoSrc.startsWith('//')) ||
                videoSrc.startsWith('https://');
            if (!isValidSrc) return;

            const poster = container.getAttribute('data-video-poster');
            const title = container.getAttribute('data-video-title') || 'Video player';
            const video = document.createElement('video');
            video.className = 'video-card__player';
            video.controls = true;
            video.autoplay = true;
            video.playsInline = true;
            video.preload = 'auto';
            video.setAttribute('playsinline', '');
            video.setAttribute('webkit-playsinline', '');
            video.setAttribute('aria-label', title);
            if (poster) {
                video.poster = poster;
            }
            const source = document.createElement('source');
            source.src = videoSrc;
            const cleanSrc = videoSrc.split(/[?#]/, 1)[0].toLowerCase();
            if (cleanSrc.endsWith('.mp4')) {
                source.type = 'video/mp4';
            } else if (cleanSrc.endsWith('.webm')) {
                source.type = 'video/webm';
            }
            video.appendChild(source);

            const isMarathi = document.documentElement.lang === 'mr';
            const fallback = document.createElement('div');
            fallback.className = 'video-player-fallback';
            fallback.setAttribute('data-video-fallback', '');
            fallback.setAttribute('role', 'status');
            fallback.hidden = true;
            const fbTitle = document.createElement('span');
            fbTitle.className = 'video-player-fallback__title';
            fbTitle.textContent = isMarathi ? 'व्हिडिओ उपलब्ध नाही' : 'Video Unavailable';
            const fbText = document.createElement('span');
            fbText.className = 'video-player-fallback__text';
            fbText.textContent = isMarathi ? 'हा व्हिडिओ लोड होऊ शकला नाही.' : 'This video could not be loaded.';
            fallback.append(fbTitle, fbText);

            hideTileCaption(container);
            container.setAttribute('data-video-player-box', '');
            container.innerHTML = '';
            container.append(video, fallback);

            if (videoManager) {
                videoManager.registerVideo(video);
                videoManager.pauseAllExcept(video);
            }

            const playPromise = video.play();
            if (playPromise && typeof playPromise.catch === 'function') {
                playPromise.catch(() => {});
            }
        }
    });
}

function initPostLikes() {
    document.querySelectorAll("[data-post-like]").forEach((button) => {
        const stateUrl = button.getAttribute("data-state-url");
        const likeUrl = button.getAttribute("data-like-url");
        const count = button.querySelector("[data-like-count]");
        const label = button.querySelector("[data-like-label]");
        if (!stateUrl || !likeUrl || !count) return;
        const isMarathi = document.documentElement.lang === "mr";
        let popTimeout;

        const applyState = (liked, likes, animate = false) => {
            const safeLikes = Math.max(0, Number(likes) || 0);
            const isLiked = Boolean(liked) && safeLikes > 0;
            button.setAttribute("aria-pressed", isLiked ? "true" : "false");
            button.classList.toggle("is-liked", isLiked);
            count.textContent = String(safeLikes);
            if (label) {
                label.textContent = isMarathi ? "आवडले" : "Liked";
            }
            button.setAttribute(
                "aria-label",
                isLiked
                    ? (isMarathi ? "आवड काढून टाका" : "Unlike this post")
                    : (isMarathi ? "पोस्ट आवडली" : "Like this post")
            );
            if (animate && isLiked) {
                window.clearTimeout(popTimeout);
                button.classList.remove("is-popping");
                void button.offsetWidth;
                button.classList.add("is-popping");
                popTimeout = window.setTimeout(() => {
                    button.classList.remove("is-popping");
                }, 320);
            }
        };

        const stateReady = fetch(stateUrl, { credentials: "same-origin", headers: { Accept: "application/json" } })
            .then((response) => {
                if (!response.ok) throw new Error("Unable to load like status.");
                return response.json();
            })
            .then((payload) => applyState(Boolean(payload.liked), Number(payload.likes) || 0))
            .catch(() => {
                button.setAttribute(
                    "aria-label",
                    isMarathi ? "आवड स्थिती उपलब्ध नाही" : "Like status unavailable"
                );
            });

        button.addEventListener("click", async (event) => {
            event.stopPropagation();
            if (button.disabled) return;
            button.disabled = true;
            await stateReady;

            const previousLiked = button.getAttribute("aria-pressed") === "true";
            const previousCount = Number.parseInt(count.textContent, 10) || 0;
            const nextLiked = !previousLiked;
            applyState(nextLiked, Math.max(0, previousCount + (nextLiked ? 1 : -1)), true);
            try {
                const response = await fetch(likeUrl, {
                    method: "POST",
                    credentials: "same-origin",
                    headers: {
                        "Content-Type": "application/json",
                        "X-CSRFToken": button.getAttribute("data-csrf-token") || "",
                        Accept: "application/json",
                    },
                    body: JSON.stringify({ liked: nextLiked }),
                });
                const payload = await response.json();
                if (!response.ok) throw new Error(payload.error || "Unable to update like.");
                applyState(Boolean(payload.liked), Number(payload.likes) || 0);
            } catch (_error) {
                applyState(previousLiked, previousCount);
                button.setAttribute(
                    "aria-label",
                    isMarathi
                        ? "आवड बदलता आली नाही. पुन्हा प्रयत्न करा."
                        : "Could not update like. Please try again."
                );
            } finally {
                button.disabled = false;
            }
        });
    });
}

function initScrollReveals() {
    const targets = Array.from(document.querySelectorAll('[data-reveal]'));
    if (targets.length === 0) return;

    const prefersReducedMotion =
        typeof window.matchMedia === 'function' &&
        window.matchMedia('(prefers-reduced-motion: reduce)').matches;

    if (prefersReducedMotion || typeof IntersectionObserver !== 'function') {
        targets.forEach((el) => el.classList.add('is-revealed'));
        return;
    }

    document.documentElement.classList.add('has-reveal-js');

    const observer = new IntersectionObserver(
        (entries) => {
            entries.forEach((entry) => {
                if (entry.isIntersecting) {
                    entry.target.classList.add('is-revealed');
                    observer.unobserve(entry.target);
                }
            });
        },
        { threshold: 0.12, rootMargin: '0px 0px -24px 0px' }
    );

    targets.forEach((el) => {
        const rect = el.getBoundingClientRect();
        if (rect.top < window.innerHeight * 0.96) {
            el.classList.add('is-revealed');
        } else {
            observer.observe(el);
        }
    });
}

function initLegalPageNavigation() {
    const toc = document.querySelector('[data-legal-toc]');
    if (!toc) return;

    const links = Array.from(toc.querySelectorAll('[data-legal-toc-link]'));
    const sections = links
        .map((link) => document.getElementById(link.getAttribute('data-legal-toc-link')))
        .filter(Boolean);
    if (links.length === 0 || sections.length === 0) return;

    const mobileLayout = window.matchMedia('(max-width: 42rem)');
    const syncDisclosure = () => {
        toc.open = !mobileLayout.matches;
    };
    syncDisclosure();

    if (typeof mobileLayout.addEventListener === 'function') {
        mobileLayout.addEventListener('change', syncDisclosure);
    } else {
        mobileLayout.addListener(syncDisclosure);
    }

    const setActiveLink = (activeId) => {
        links.forEach((link) => {
            if (link.getAttribute('data-legal-toc-link') === activeId) {
                link.setAttribute('aria-current', 'location');
            } else {
                link.removeAttribute('aria-current');
            }
        });
    };

    if (typeof IntersectionObserver !== 'function') return;

    const observer = new IntersectionObserver(
        (entries) => {
            const visibleSections = entries
                .filter((entry) => entry.isIntersecting)
                .sort((a, b) => a.boundingClientRect.top - b.boundingClientRect.top);
            if (visibleSections.length > 0) {
                setActiveLink(visibleSections[0].target.id);
            }
        },
        { rootMargin: '-10% 0px -75% 0px', threshold: 0 }
    );

    sections.forEach((section) => observer.observe(section));
}

function initPortfolioCarousel() {
    const root = document.querySelector('[data-portfolio-carousel]');
    if (!root) return;

    const viewport = root.querySelector('[data-carousel-viewport]');
    const track = root.querySelector('[data-carousel-track]');
    if (!viewport || !track) return;

    const prevBtn = root.querySelector('[data-carousel-prev]');
    const nextBtn = root.querySelector('[data-carousel-next]');
    const originals = Array.from(track.querySelectorAll('[data-portfolio-card]'));
    const count = originals.length;
    if (count < 2) return;

    const AUTOPLAY_INTERVAL_MS = 1800;
    const TRANSITION_MS = 500;
    const TRANSITION_EASING = 'cubic-bezier(0.22, 1, 0.36, 1)';
    const DESKTOP_WEIGHTS = [1.05, 0.92, 1.62, 0.92, 1.05];
    const DESKTOP_MQ = window.matchMedia('(min-width: 64rem)');
    const TABLET_MQ = window.matchMedia('(min-width: 48rem)');
    const REDUCED_MOTION_MQ =
        typeof window.matchMedia === 'function'
            ? window.matchMedia('(prefers-reduced-motion: reduce)')
            : null;

    let isActive = false;
    let clones = [];
    let currentIndex = count; // Points to the first original card inside [beforeClones][originals][afterClones]
    let autoplayTimer = null;
    let snapFallbackTimer = null;
    let resizeRaf = null;
    let isHovered = false;
    let isFocused = false;
    let isDragging = false;
    let isAnimating = false;
    let suppressNextClick = false;
    let pointerId = null;
    let dragStartX = 0;
    let dragStartY = 0;
    let dragDeltaX = 0;
    let baseTranslateX = 0;
    let dragAxisLocked = null;

    function getGapPx() {
        return DESKTOP_MQ.matches ? 16 : 14.4;
    }

    function getEdgePaddingPx() {
        return DESKTOP_MQ.matches ? 9.6 : 0; // Matches 0.6rem padding-inline on desktop
    }

    function getContentWidth() {
        // Use root width so viewport's negative margins / bleed padding don't skew card sizing.
        const rootWidth = root.getBoundingClientRect().width;
        return Math.max(0, rootWidth - getEdgePaddingPx() * 2);
    }

    function computeItemWidths() {
        const contentWidth = getContentWidth();
        const gap = getGapPx();

        if (DESKTOP_MQ.matches && count === 5) {
            const totalWeight = DESKTOP_WEIGHTS.reduce((sum, w) => sum + w, 0);
            const available = Math.max(0, contentWidth - gap * (count - 1));
            return DESKTOP_WEIGHTS.map((w) => (available * w) / totalWeight);
        }

        const visible = DESKTOP_MQ.matches ? Math.min(count, 4) : TABLET_MQ.matches ? 3 : 2;
        const available = Math.max(0, contentWidth - gap * (visible - 1));
        const width = available / visible;
        return originals.map(() => width);
    }

    function allItems() {
        return Array.from(track.children);
    }

    function layoutTrack() {
        if (!isActive) return;
        const widths = computeItemWidths();
        const gap = getGapPx();
        const items = allItems();

        track.style.gap = `${gap}px`;
        items.forEach((item, idx) => {
            const originalIdx = idx % count;
            item.style.width = `${widths[originalIdx]}px`;
        });

        applyTranslateForIndex(currentIndex, false);
    }

    function getOffsetForIndex(index) {
        const widths = computeItemWidths();
        const gap = getGapPx();
        let offset = 0;
        for (let i = 0; i < index; i += 1) {
            offset += widths[i % count] + gap;
        }
        // Align first visible card inside the root box (accounting for viewport bleed padding + desktop inset)
        const leadShift = getEdgePaddingPx();
        return offset - leadShift;
    }

    function setTrackTransform(translateX, animate) {
        if (animate) {
            track.style.transition = `transform ${TRANSITION_MS}ms ${TRANSITION_EASING}`;
        } else {
            track.style.transition = 'none';
        }
        track.style.transform = `translate3d(${translateX}px, 0, 0)`;
    }

    function applyTranslateForIndex(index, animate) {
        const targetX = -getOffsetForIndex(index);
        baseTranslateX = targetX;
        setTrackTransform(targetX, animate);
    }

    function clearSnapFallback() {
        if (snapFallbackTimer !== null) {
            window.clearTimeout(snapFallbackTimer);
            snapFallbackTimer = null;
        }
    }

    function normalizeIndexIfNeeded() {
        clearSnapFallback();
        isAnimating = false;
        let snapped = false;
        if (currentIndex >= count * 2) {
            currentIndex -= count;
            snapped = true;
        } else if (currentIndex < count) {
            currentIndex += count;
            snapped = true;
        }
        if (snapped) {
            applyTranslateForIndex(currentIndex, false);
            // Force style flush so the next transition starts cleanly from the normalized position.
            void track.offsetWidth;
        }
    }

    function goToIndex(nextIndex) {
        if (!isActive) return;
        clearSnapFallback();
        currentIndex = nextIndex;
        isAnimating = true;
        applyTranslateForIndex(currentIndex, true);
        snapFallbackTimer = window.setTimeout(normalizeIndexIfNeeded, TRANSITION_MS + 60);
    }

    function step(delta) {
        if (!isActive || isDragging) return;
        if (isAnimating) {
            normalizeIndexIfNeeded();
        }
        goToIndex(currentIndex + delta);
    }

    function stopAutoplay() {
        if (autoplayTimer !== null) {
            window.clearInterval(autoplayTimer);
            autoplayTimer = null;
        }
    }

    function shouldPause() {
        return !isActive || isHovered || isFocused || isDragging || document.hidden;
    }

    function startAutoplay() {
        stopAutoplay();
        if (shouldPause()) return;
        autoplayTimer = window.setInterval(() => {
            if (!shouldPause()) {
                step(1);
            }
        }, AUTOPLAY_INTERVAL_MS);
    }

    function createClone(node, originalIdx) {
        const clone = node.cloneNode(true);
        clone.setAttribute('aria-hidden', 'true');
        clone.setAttribute('data-carousel-clone', 'true');
        const trigger = clone.querySelector('[data-lightbox-trigger]');
        if (trigger) {
            trigger.removeAttribute('data-lightbox-trigger');
            trigger.setAttribute('tabindex', '-1');
            trigger.addEventListener('click', (event) => {
                if (suppressNextClick) {
                    event.preventDefault();
                    event.stopPropagation();
                    return;
                }
                const originalTrigger = originals[originalIdx].querySelector('[data-lightbox-trigger]');
                if (originalTrigger) {
                    originalTrigger.click();
                }
            });
        }
        return clone;
    }

    function handleTransitionEnd(event) {
        if (event.target !== track || event.propertyName !== 'transform') return;
        normalizeIndexIfNeeded();
    }

    function handleCaptureClick(event) {
        if (suppressNextClick) {
            event.preventDefault();
            event.stopPropagation();
            suppressNextClick = false;
        }
    }

    function handleMouseEnter() {
        isHovered = true;
        stopAutoplay();
    }

    function handleMouseLeave() {
        isHovered = false;
        startAutoplay();
    }

    function handleFocusIn() {
        isFocused = true;
        stopAutoplay();
    }

    function handleFocusOut(event) {
        if (!root.contains(event.relatedTarget)) {
            isFocused = false;
            startAutoplay();
        }
    }

    function handleVisibilityChange() {
        if (document.hidden) {
            stopAutoplay();
        } else {
            startAutoplay();
        }
    }

    function handlePointerDown(event) {
        if (!isActive || event.button > 0) return;
        if (event.target.closest('[data-carousel-prev], [data-carousel-next]')) return;

        if (isAnimating) {
            normalizeIndexIfNeeded();
        }
        isDragging = true;
        pointerId = event.pointerId;
        dragStartX = event.clientX;
        dragStartY = event.clientY;
        dragDeltaX = 0;
        dragAxisLocked = null;
        suppressNextClick = false;
        stopAutoplay();
        root.classList.add('is-dragging');
        if (typeof viewport.setPointerCapture === 'function') {
            try {
                viewport.setPointerCapture(pointerId);
            } catch (_err) {
                // Ignore synthetic pointers that don't support capture.
            }
        }
    }

    function handlePointerMove(event) {
        if (!isDragging || event.pointerId !== pointerId) return;
        const dx = event.clientX - dragStartX;
        const dy = event.clientY - dragStartY;

        if (dragAxisLocked === null && (Math.abs(dx) > 5 || Math.abs(dy) > 5)) {
            dragAxisLocked = Math.abs(dx) >= Math.abs(dy) ? 'x' : 'y';
            if (dragAxisLocked === 'y') {
                endDrag(false);
                return;
            }
        }

        if (dragAxisLocked !== 'x') return;
        dragDeltaX = dx;
        if (Math.abs(dx) > 6) {
            suppressNextClick = true;
        }
        setTrackTransform(baseTranslateX + dragDeltaX, false);
    }

    function endDrag(shouldCommit) {
        if (!isDragging) return;
        const dx = dragDeltaX;
        const wasLockedX = dragAxisLocked === 'x';
        isDragging = false;
        dragAxisLocked = null;
        dragDeltaX = 0;
        root.classList.remove('is-dragging');

        if (pointerId !== null && typeof viewport.releasePointerCapture === 'function') {
            try {
                if (viewport.hasPointerCapture(pointerId)) {
                    viewport.releasePointerCapture(pointerId);
                }
            } catch (_err) {
                // Ignore release errors.
            }
        }
        pointerId = null;

        if (shouldCommit && wasLockedX) {
            const widths = computeItemWidths();
            const stepWidth = widths[currentIndex % count] + getGapPx();
            const threshold = Math.min(72, stepWidth * 0.2);

            if (dx <= -threshold) {
                goToIndex(currentIndex + 1);
            } else if (dx >= threshold) {
                goToIndex(currentIndex - 1);
            } else {
                goToIndex(currentIndex);
            }
        } else {
            applyTranslateForIndex(currentIndex, false);
        }

        if (suppressNextClick) {
            window.setTimeout(() => {
                suppressNextClick = false;
            }, 60);
        }
        startAutoplay();
    }

    function handlePointerUp(event) {
        if (event.pointerId === pointerId) {
            endDrag(true);
        }
    }

    function handlePointerCancel(event) {
        if (event.pointerId === pointerId) {
            endDrag(false);
        }
    }

    function handleResize() {
        if (!isActive) return;
        if (resizeRaf !== null) {
            window.cancelAnimationFrame(resizeRaf);
        }
        resizeRaf = window.requestAnimationFrame(() => {
            resizeRaf = null;
            layoutTrack();
        });
    }

    function handlePrevClick() {
        step(-1);
        startAutoplay();
    }

    function handleNextClick() {
        step(1);
        startAutoplay();
    }

    function activate() {
        if (isActive) return;
        isActive = true;

        const beforeFrag = document.createDocumentFragment();
        const afterFrag = document.createDocumentFragment();
        clones = [];

        originals.forEach((node, idx) => {
            const cloneBefore = createClone(node, idx);
            const cloneAfter = createClone(node, idx);
            clones.push(cloneBefore, cloneAfter);
            beforeFrag.appendChild(cloneBefore);
            afterFrag.appendChild(cloneAfter);
        });

        track.insertBefore(beforeFrag, track.firstChild);
        track.appendChild(afterFrag);

        root.classList.add('is-carousel');
        root.setAttribute('data-carousel-ready', 'true');
        if (prevBtn) prevBtn.hidden = false;
        if (nextBtn) nextBtn.hidden = false;

        currentIndex = count;
        layoutTrack();

        track.addEventListener('transitionend', handleTransitionEnd);
        track.addEventListener('click', handleCaptureClick, true);
        root.addEventListener('mouseenter', handleMouseEnter);
        root.addEventListener('mouseleave', handleMouseLeave);
        root.addEventListener('focusin', handleFocusIn);
        root.addEventListener('focusout', handleFocusOut);
        viewport.addEventListener('pointerdown', handlePointerDown);
        window.addEventListener('pointermove', handlePointerMove);
        window.addEventListener('pointerup', handlePointerUp);
        window.addEventListener('pointercancel', handlePointerCancel);
        window.addEventListener('resize', handleResize, { passive: true });
        document.addEventListener('visibilitychange', handleVisibilityChange);
        if (prevBtn) prevBtn.addEventListener('click', handlePrevClick);
        if (nextBtn) nextBtn.addEventListener('click', handleNextClick);

        startAutoplay();
    }

    function deactivate() {
        if (!isActive) return;
        isActive = false;
        stopAutoplay();
        clearSnapFallback();
        if (resizeRaf !== null) {
            window.cancelAnimationFrame(resizeRaf);
            resizeRaf = null;
        }

        track.removeEventListener('transitionend', handleTransitionEnd);
        track.removeEventListener('click', handleCaptureClick, true);
        root.removeEventListener('mouseenter', handleMouseEnter);
        root.removeEventListener('mouseleave', handleMouseLeave);
        root.removeEventListener('focusin', handleFocusIn);
        root.removeEventListener('focusout', handleFocusOut);
        viewport.removeEventListener('pointerdown', handlePointerDown);
        window.removeEventListener('pointermove', handlePointerMove);
        window.removeEventListener('pointerup', handlePointerUp);
        window.removeEventListener('pointercancel', handlePointerCancel);
        window.removeEventListener('resize', handleResize);
        document.removeEventListener('visibilitychange', handleVisibilityChange);
        if (prevBtn) prevBtn.removeEventListener('click', handlePrevClick);
        if (nextBtn) nextBtn.removeEventListener('click', handleNextClick);

        clones.forEach((clone) => clone.remove());
        clones = [];
        originals.forEach((item) => {
            item.style.width = '';
        });
        track.style.gap = '';
        track.style.transition = '';
        track.style.transform = '';

        root.classList.remove('is-carousel', 'is-dragging');
        root.removeAttribute('data-carousel-ready');
        if (prevBtn) prevBtn.hidden = true;
        if (nextBtn) nextBtn.hidden = true;
    }

    function syncMotionPreference() {
        if (REDUCED_MOTION_MQ && REDUCED_MOTION_MQ.matches) {
            deactivate();
        } else {
            activate();
        }
    }

    syncMotionPreference();

    if (REDUCED_MOTION_MQ) {
        if (typeof REDUCED_MOTION_MQ.addEventListener === 'function') {
            REDUCED_MOTION_MQ.addEventListener('change', syncMotionPreference);
        } else if (typeof REDUCED_MOTION_MQ.addListener === 'function') {
            REDUCED_MOTION_MQ.addListener(syncMotionPreference);
        }
    }

    window.addEventListener('pagehide', stopAutoplay);
    window.addEventListener('pageshow', () => {
        if (isActive) {
            startAutoplay();
        }
    });
}

function initImageFallbacks() {
    document.querySelectorAll('img[data-fallback-src]').forEach((img) => {
        const applyFallback = () => {
            const fallback = img.getAttribute('data-fallback-src');
            if (!fallback) return;
            img.removeAttribute('data-fallback-src');
            img.src = fallback;
        };
        if (img.complete && img.naturalWidth === 0) {
            applyFallback();
        } else {
            img.addEventListener('error', applyFallback, { once: true });
        }
    });
}

document.addEventListener('DOMContentLoaded', () => {
    const videoManager = initVideoPlaybackManager();
    initImageFallbacks();
    initMobileDrawer();
    initDismissibleAlerts();
    initPublicSubmitGuard();
    initUploadPreview();
    initPortfolioFilters();
    initVideoEmbeds(videoManager);
    initPostLikes();
    initPortfolioLightbox();
    initPortfolioCarousel();
    initScrollReveals();
    initLegalPageNavigation();
});
