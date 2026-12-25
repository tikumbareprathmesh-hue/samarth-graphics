/**
 * Samarth Graphics — Centralized Single-Video Playback Manager
 *
 * Ensures only ONE video (HTML5 <video> or YouTube/Vimeo <iframe> embed)
 * can play at any time across the entire website, including lazy-loaded,
 * dynamically injected, and paginated video galleries.
 */

const YOUTUBE_EMBED_HOSTS = new Set([
    'youtube.com',
    'www.youtube.com',
    'm.youtube.com',
    'youtube-nocookie.com',
    'www.youtube-nocookie.com',
]);

const VIMEO_EMBED_HOSTS = new Set([
    'player.vimeo.com',
]);

const TRUSTED_EMBED_ORIGINS = new Set([
    'https://www.youtube.com',
    'https://youtube.com',
    'https://www.youtube-nocookie.com',
    'https://youtube-nocookie.com',
    'https://player.vimeo.com',
]);

function parseEmbedUrl(rawUrl) {
    if (!rawUrl || typeof rawUrl !== 'string') return null;
    try {
        const parsed = new URL(rawUrl, window.location.origin);
        if (parsed.protocol !== 'https:') return null;
        return parsed;
    } catch {
        return null;
    }
}

function getEmbedProvider(iframe) {
    if (!(iframe instanceof HTMLIFrameElement)) return null;
    const rawSrc = iframe.getAttribute('src') || iframe.src;
    const url = parseEmbedUrl(rawSrc);
    if (!url) return null;
    const host = url.hostname.toLowerCase();
    if (YOUTUBE_EMBED_HOSTS.has(host)) return { type: 'youtube', url };
    if (VIMEO_EMBED_HOSTS.has(host)) return { type: 'vimeo', url };
    return null;
}

/**
 * Enable YouTube IFrame postMessage API and inline mobile playback on lazy-loaded
 * YouTube embed URLs without altering the underlying video path, ID, or database URL.
 */
export function prepareLazyEmbedUrl(rawUrl) {
    const url = parseEmbedUrl(rawUrl);
    if (!url) return rawUrl;
    const host = url.hostname.toLowerCase();
    if (YOUTUBE_EMBED_HOSTS.has(host)) {
        let changed = false;
        if (!url.searchParams.has('enablejsapi')) {
            url.searchParams.set('enablejsapi', '1');
            changed = true;
        }
        if (!url.searchParams.has('playsinline')) {
            url.searchParams.set('playsinline', '1');
            changed = true;
        }
        if (changed) {
            return url.toString();
        }
    }
    return rawUrl;
}

export class VideoPlaybackManager {
    constructor() {
        this.activeVideo = null;
        this.activeEmbed = null;
        this.boundVideos = new WeakSet();
        this.boundIframes = new WeakSet();
        this.activatedIframes = new WeakSet();
        this.observer = null;
        this.initialized = false;
        this.isPageUnloading = false;

        this.handleCapturePlay = this.handleCapturePlay.bind(this);
        this.handleWindowMessage = this.handleWindowMessage.bind(this);
        this.handleWindowBlur = this.handleWindowBlur.bind(this);
        this.handleMutations = this.handleMutations.bind(this);
        this.handleBeforeUnload = () => {
            this.isPageUnloading = true;
        };
        this.handlePageShow = () => {
            this.isPageUnloading = false;
        };
    }

    init() {
        if (this.initialized) return this;
        this.initialized = true;
        this.isPageUnloading = false;

        this.scan(document);
        document.addEventListener('play', this.handleCapturePlay, true);
        window.addEventListener('message', this.handleWindowMessage);
        window.addEventListener('blur', this.handleWindowBlur);
        window.addEventListener('beforeunload', this.handleBeforeUnload);
        window.addEventListener('pagehide', this.handleBeforeUnload);
        window.addEventListener('pageshow', this.handlePageShow);

        if (typeof MutationObserver === 'function') {
            const observeRoot = document.body || document.documentElement;
            if (observeRoot) {
                this.observer = new MutationObserver(this.handleMutations);
                this.observer.observe(observeRoot, {
                    childList: true,
                    subtree: true,
                });
            }
        }

        return this;
    }

    destroy() {
        if (!this.initialized) return;
        this.initialized = false;

        document.removeEventListener('play', this.handleCapturePlay, true);
        window.removeEventListener('message', this.handleWindowMessage);
        window.removeEventListener('blur', this.handleWindowBlur);
        window.removeEventListener('beforeunload', this.handleBeforeUnload);
        window.removeEventListener('pagehide', this.handleBeforeUnload);
        window.removeEventListener('pageshow', this.handlePageShow);

        if (this.observer) {
            this.observer.disconnect();
            this.observer = null;
        }

        this.activeVideo = null;
        this.activeEmbed = null;
    }

    getActiveVideo() {
        return this.activeVideo;
    }

    getActiveEmbed() {
        return this.activeEmbed;
    }

    scan(root = document) {
        if (!root) return;
        if (root instanceof HTMLVideoElement) {
            this.registerVideo(root);
            return;
        }
        if (root instanceof HTMLIFrameElement) {
            this.registerIframe(root);
            return;
        }
        if (typeof root.querySelectorAll !== 'function') return;

        root.querySelectorAll('video').forEach((video) => {
            this.registerVideo(video);
        });
        root.querySelectorAll('iframe').forEach((iframe) => {
            this.registerIframe(iframe);
        });
    }

    registerVideo(video) {
        if (!(video instanceof HTMLVideoElement)) return false;
        if (this.boundVideos.has(video)) return false;

        this.boundVideos.add(video);

        let touchStartPoint = null;
        let pausedAtTouchStart = video.paused;
        let nativeStateChanged = false;
        let lastTouchToggleAt = 0;

        const box = video.closest('[data-video-player-box]');
        video.addEventListener('play', () => {
            nativeStateChanged = true;
            if (box) box.classList.add('is-playing');
            this.handleVideoPlay(video);
        });

        video.addEventListener('playing', () => {
            if (box) box.classList.add('is-playing');
            this.enforceSinglePlayback(video);
        });

        const clearIfInactive = () => {
            nativeStateChanged = true;
            if (box && (video.paused || video.ended)) {
                box.classList.remove('is-playing');
            }
            if (this.activeVideo === video && (video.paused || video.ended)) {
                this.activeVideo = null;
            }
        };

        video.addEventListener('pause', clearIfInactive);
        video.addEventListener('ended', clearIfInactive);

        video.addEventListener(
            'touchstart',
            (event) => {
                if (event.touches.length !== 1) {
                    touchStartPoint = null;
                    return;
                }
                const touch = event.touches[0];
                touchStartPoint = { x: touch.clientX, y: touch.clientY };
                pausedAtTouchStart = video.paused;
                nativeStateChanged = false;
            },
            { passive: true }
        );

        video.addEventListener(
            'touchend',
            (event) => {
                if (!touchStartPoint || event.changedTouches.length !== 1) {
                    touchStartPoint = null;
                    return;
                }
                const touch = event.changedTouches[0];
                const dx = Math.abs(touch.clientX - touchStartPoint.x);
                const dy = Math.abs(touch.clientY - touchStartPoint.y);
                touchStartPoint = null;

                // Ignore scroll/swipe gestures.
                if (dx > 12 || dy > 12) return;

                // Leave taps inside the bottom native controls strip to browser controls.
                const rect = video.getBoundingClientRect();
                const controlsHeight = Math.min(56, Math.round(rect.height * 0.42));
                if (rect.height > 40 && touch.clientY >= rect.bottom - controlsHeight) {
                    return;
                }

                // If native controls already toggled playback during this touch, do not double-toggle.
                if (nativeStateChanged || video.paused !== pausedAtTouchStart) {
                    return;
                }

                // Prevent native mobile double-tap-to-seek overlay / duplicate synthetic click.
                if (event.cancelable) {
                    event.preventDefault();
                }

                lastTouchToggleAt = performance.now();
                if (video.paused) {
                    this.pauseAllExcept(video);
                    const playPromise = video.play();
                    if (playPromise && typeof playPromise.catch === 'function') {
                        playPromise.catch(() => {});
                    }
                } else {
                    video.pause();
                }
            },
            { passive: false }
        );

        video.addEventListener('click', (event) => {
            if (lastTouchToggleAt && performance.now() - lastTouchToggleAt < 450) {
                lastTouchToggleAt = 0;
                const rect = video.getBoundingClientRect();
                const controlsHeight = Math.min(56, Math.round(rect.height * 0.42));
                if (rect.height <= 40 || event.clientY < rect.bottom - controlsHeight) {
                    event.preventDefault();
                }
            }
        });

        this.bindFallbackHandlers(video);

        if (!video.paused && !video.ended && this.activeVideo !== video) {
            this.handleVideoPlay(video);
        }

        return true;
    }

    bindFallbackHandlers(video) {
        const box = video.closest('[data-video-player-box]');
        const fallback = box && box.querySelector('[data-video-fallback]');
        if (!box || !fallback) return;

        const showFallback = () => {
            if (this.isPageUnloading || video.readyState > 0) return;
            video.hidden = true;
            fallback.hidden = false;
            box.classList.add('is-unavailable');
            box.classList.remove('is-playing');
            if (this.activeVideo === video) {
                this.activeVideo = null;
            }
        };

        const clearFallback = () => {
            video.hidden = false;
            fallback.hidden = true;
            box.classList.remove('is-unavailable');
        };

        video.addEventListener('loadedmetadata', clearFallback);
        video.addEventListener('loadeddata', clearFallback);
        video.addEventListener('canplay', clearFallback);
        video.addEventListener('error', () => {
            if (!this.isPageUnloading && (!video.error || video.error.code !== 1)) {
                showFallback();
            }
        });

        const sources = Array.from(video.querySelectorAll('source'));
        if (sources.length > 0) {
            const lastSource = sources[sources.length - 1];
            lastSource.addEventListener('error', () => {
                queueMicrotask(() => {
                    if (
                        !this.isPageUnloading &&
                        video.readyState === 0 &&
                        (video.networkState === 3 || video.error)
                    ) {
                        showFallback();
                    }
                });
            });
        }

        if (
            (video.error && video.error.code !== 1) ||
            (video.networkState === 3 && video.readyState === 0)
        ) {
            showFallback();
        }
    }

    registerIframe(iframe) {
        if (!(iframe instanceof HTMLIFrameElement)) return false;
        if (this.boundIframes.has(iframe)) return false;
        if (!getEmbedProvider(iframe)) return false;

        this.boundIframes.add(iframe);

        const subscribeToEvents = () => {
            const current = getEmbedProvider(iframe);
            if (!current || !iframe.contentWindow) return;
            try {
                if (current.type === 'youtube' && current.url.searchParams.get('enablejsapi') === '1') {
                    iframe.contentWindow.postMessage(
                        JSON.stringify({ event: 'listening' }),
                        current.url.origin
                    );
                } else if (current.type === 'vimeo') {
                    for (const evt of ['play', 'pause', 'finish', 'ended']) {
                        iframe.contentWindow.postMessage(
                            JSON.stringify({ method: 'addEventListener', value: evt }),
                            current.url.origin
                        );
                    }
                }
            } catch {
                // Ignore cross-origin postMessage errors before iframe readiness.
            }
        };

        iframe.addEventListener('load', subscribeToEvents);
        return true;
    }

    handleCapturePlay(event) {
        const target = event.target;
        if (!(target instanceof HTMLVideoElement)) return;

        // If already bound, its direct 'play' listener will handle playback transition.
        if (this.boundVideos.has(target)) return;

        // Handle dynamically created <video> played synchronously before MutationObserver runs.
        this.handleVideoPlay(target);
        queueMicrotask(() => {
            this.registerVideo(target);
        });
    }

    handleVideoPlay(video) {
        if (!(video instanceof HTMLVideoElement)) return;

        const previousVideo = this.activeVideo;
        this.activeVideo = video;

        if (previousVideo && previousVideo !== video && !previousVideo.paused) {
            previousVideo.pause();
        }

        this.pauseAllVideos(video);
        this.pauseOtherEmbeds(null);
    }

    enforceSinglePlayback(video) {
        if (!(video instanceof HTMLVideoElement) || video.paused || video.ended) return;

        const hasOtherPlayingVideo = Array.from(document.querySelectorAll('video')).some(
            (candidate) => candidate !== video && !candidate.paused
        );
        if (this.activeVideo !== video || hasOtherPlayingVideo || this.activeEmbed !== null) {
            this.handleVideoPlay(video);
        }
    }

    handleEmbedPlay(iframe) {
        if (!(iframe instanceof HTMLIFrameElement)) return;

        const previousEmbed = this.activeEmbed;
        this.activeEmbed = iframe;
        this.activatedIframes.add(iframe);

        this.pauseAllVideos(null);

        if (previousEmbed && previousEmbed !== iframe) {
            this.pauseIframe(previousEmbed);
        }
        this.pauseOtherEmbeds(iframe);
    }

    pauseAllExcept(exceptVideo = null, exceptEmbed = null) {
        this.pauseAllVideos(exceptVideo);
        this.pauseOtherEmbeds(exceptEmbed);
        if (this.activeVideo !== exceptVideo) {
            this.activeVideo = null;
        }
        if (this.activeEmbed !== exceptEmbed) {
            this.activeEmbed = null;
        }
    }

    pauseAllVideos(exceptVideo = null) {
        if (this.activeVideo && this.activeVideo !== exceptVideo && !this.activeVideo.paused) {
            this.activeVideo.pause();
        }
        document.querySelectorAll('video').forEach((candidate) => {
            if (candidate !== exceptVideo && !candidate.paused) {
                candidate.pause();
            }
        });
    }

    pauseOtherEmbeds(exceptEmbed = null) {
        if (this.activeEmbed && this.activeEmbed !== exceptEmbed) {
            this.pauseIframe(this.activeEmbed);
            if (!exceptEmbed) {
                this.activeEmbed = null;
            }
        }

        document.querySelectorAll('iframe').forEach((candidate) => {
            if (candidate === exceptEmbed) return;
            const provider = getEmbedProvider(candidate);
            if (!provider) return;
            const canPostPause =
                provider.type === 'vimeo' ||
                (provider.type === 'youtube' && provider.url.searchParams.get('enablejsapi') === '1');
            if (canPostPause || this.activatedIframes.has(candidate)) {
                this.pauseIframe(candidate);
            }
        });
    }

    pauseIframe(iframe) {
        if (!(iframe instanceof HTMLIFrameElement)) return;
        const provider = getEmbedProvider(iframe);
        if (!provider) return;

        const targetOrigin = provider.url.origin;
        if (provider.type === 'youtube') {
            const hasJsApi = provider.url.searchParams.get('enablejsapi') === '1';
            if (iframe.contentWindow) {
                try {
                    iframe.contentWindow.postMessage(
                        JSON.stringify({ event: 'command', func: 'pauseVideo', args: [] }),
                        targetOrigin
                    );
                } catch {
                    // Ignore cross-origin postMessage restrictions.
                }
            }
            if (!hasJsApi && this.activatedIframes.has(iframe)) {
                const currentSrc = iframe.getAttribute('src');
                if (currentSrc) {
                    iframe.setAttribute('src', currentSrc);
                }
                this.activatedIframes.delete(iframe);
            }
        } else if (provider.type === 'vimeo') {
            if (iframe.contentWindow) {
                try {
                    iframe.contentWindow.postMessage(
                        JSON.stringify({ method: 'pause' }),
                        targetOrigin
                    );
                } catch {
                    // Ignore cross-origin postMessage restrictions.
                }
            }
        }
    }

    handleWindowMessage(event) {
        if (!TRUSTED_EMBED_ORIGINS.has(event.origin)) return;

        let payload = event.data;
        if (typeof payload === 'string') {
            try {
                payload = JSON.parse(payload);
            } catch {
                return;
            }
        }
        if (!payload || typeof payload !== 'object') return;

        const sourceIframe = Array.from(document.querySelectorAll('iframe')).find(
            (frame) => frame.contentWindow === event.source
        );
        if (!sourceIframe) return;

        const ytState =
            payload.event === 'onStateChange'
                ? payload.info
                : payload.event === 'infoDelivery' && payload.info && typeof payload.info.playerState === 'number'
                  ? payload.info.playerState
                  : null;

        if (ytState === 1) {
            this.handleEmbedPlay(sourceIframe);
            return;
        }
        if (ytState === 2 || ytState === 0) {
            if (this.activeEmbed === sourceIframe) {
                this.activeEmbed = null;
            }
            return;
        }

        if (payload.event === 'ready') {
            this.registerIframe(sourceIframe);
            const provider = getEmbedProvider(sourceIframe);
            if (provider && sourceIframe.contentWindow) {
                for (const evt of ['play', 'pause', 'finish', 'ended']) {
                    try {
                        sourceIframe.contentWindow.postMessage(
                            JSON.stringify({ method: 'addEventListener', value: evt }),
                            provider.url.origin
                        );
                    } catch {
                        // Ignore cross-origin postMessage restrictions.
                    }
                }
            }
            return;
        }

        if (payload.event === 'play') {
            this.handleEmbedPlay(sourceIframe);
        } else if (payload.event === 'pause' || payload.event === 'finish' || payload.event === 'ended') {
            if (this.activeEmbed === sourceIframe) {
                this.activeEmbed = null;
            }
        }
    }

    handleWindowBlur() {
        window.setTimeout(() => {
            if (document.visibilityState === 'hidden' || !document.hasFocus()) return;
            const activeEl = document.activeElement;
            if (!(activeEl instanceof HTMLIFrameElement)) return;
            if (!getEmbedProvider(activeEl)) return;
            this.handleEmbedPlay(activeEl);
        }, 0);
    }

    handleMutations(mutations) {
        for (const mutation of mutations) {
            if (mutation.removedNodes && mutation.removedNodes.length > 0) {
                if (this.activeVideo && !this.activeVideo.isConnected) {
                    if (!this.activeVideo.paused) {
                        this.activeVideo.pause();
                    }
                    this.activeVideo = null;
                }
                if (this.activeEmbed && !this.activeEmbed.isConnected) {
                    this.activeEmbed = null;
                }
            }

            if (mutation.addedNodes && mutation.addedNodes.length > 0) {
                for (const node of mutation.addedNodes) {
                    if (node instanceof Element) {
                        this.scan(node);
                    }
                }
            }
        }
    }
}

let singletonManager = null;

export function getVideoPlaybackManager() {
    if (!singletonManager) {
        singletonManager = new VideoPlaybackManager();
    }
    return singletonManager;
}

export function initVideoPlaybackManager() {
    const manager = getVideoPlaybackManager();
    return manager.init();
}
