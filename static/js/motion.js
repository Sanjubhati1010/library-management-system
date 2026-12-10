(function () {
    'use strict';

    function isMotionDisabled() {
        return (
            (window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches)
            || document.documentElement.getAttribute('data-a11y') === 'on'
        );
    }

    window.lmsIsMotionDisabled = isMotionDisabled;

    // 1. Lightweight Canvas Confetti Burst (<= 380ms, zero layout impact)
    window.lmsTriggerConfetti = function (container) {
        if (!container || isMotionDisabled()) return;
        if (container.querySelector('.lms-confetti-canvas')) return;

        const rect = container.getBoundingClientRect();
        if (!rect.width || !rect.height) return;

        const canvas = document.createElement('canvas');
        canvas.className = 'lms-confetti-canvas';
        const dpr = Math.min(window.devicePixelRatio || 1, 2);
        canvas.width = Math.floor(rect.width * dpr);
        canvas.height = Math.floor(rect.height * dpr);
        container.appendChild(canvas);

        const ctx = canvas.getContext('2d');
        if (!ctx) {
            canvas.remove();
            return;
        }
        ctx.scale(dpr, dpr);

        const palette = ['#FFB020', '#2DD4BF', '#FF6B57', '#ECE7DD'];
        const originX = rect.width * 0.35;
        const originY = rect.height * 0.55;
        const particles = Array.from({ length: 18 }, function (_, idx) {
            const angle = -Math.PI * 0.85 + (idx / 17) * (Math.PI * 0.7);
            const speed = 2.6 + (idx % 4) * 1.1;
            return {
                x: originX + (idx % 3) * 18,
                y: originY,
                vx: Math.cos(angle) * speed,
                vy: Math.sin(angle) * speed - 1.2,
                size: 4 + (idx % 3) * 1.5,
                rot: (idx * 25) % 360,
                vrot: (idx % 2 === 0 ? 1 : -1) * 9,
                color: palette[idx % palette.length],
            };
        });

        const duration = 370;
        const start = performance.now();

        function tick(now) {
            const elapsed = now - start;
            const progress = Math.min(1, elapsed / duration);
            ctx.clearRect(0, 0, rect.width, rect.height);
            const alpha = Math.max(0, 1 - progress * progress);

            particles.forEach(function (p) {
                p.x += p.vx;
                p.y += p.vy;
                p.vy += 0.22;
                p.rot += p.vrot;

                ctx.save();
                ctx.globalAlpha = alpha;
                ctx.translate(p.x, p.y);
                ctx.rotate((p.rot * Math.PI) / 180);
                ctx.fillStyle = p.color;
                ctx.fillRect(-p.size / 2, -p.size / 2, p.size, p.size * 0.65);
                ctx.restore();
            });

            if (progress < 1 && !isMotionDisabled()) {
                requestAnimationFrame(tick);
            } else {
                canvas.remove();
            }
        }

        requestAnimationFrame(tick);
    };

    // 2. Book Cover Swing Open + CSS Page-Turn Exit Fallback
    const supportsViewTransitions = Boolean(
        window.CSS && typeof CSS.supports === 'function' && CSS.supports('view-transition-name', 'root')
    );

    window.addEventListener('pageshow', function () {
        document.querySelectorAll('.is-book-opening').forEach(function (el) {
            el.classList.remove('is-book-opening');
        });
        const mainEl = document.getElementById('main-content');
        if (mainEl) mainEl.classList.remove('is-page-leaving');
    });

    document.addEventListener('click', function (e) {
        if (isMotionDisabled()) return;
        if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;

        const link = e.target.closest('a[href]');
        if (!link) return;
        const href = link.getAttribute('href') || '';
        if (!href || href.startsWith('#') || href.startsWith('javascript:') || link.hasAttribute('download')) return;
        if (link.target && link.target !== '_self') return;

        let dest;
        try {
            dest = new URL(link.href, window.location.origin);
        } catch (err) {
            return;
        }
        if (dest.origin !== window.location.origin) return;
        if (dest.pathname === window.location.pathname && dest.search === window.location.search && dest.hash) return;

        const coverTarget = link.querySelector('.lms-book-cover-wrap, .lms-shelf-cover, .lms-shelf-thumb');
        if (coverTarget) {
            e.preventDefault();
            coverTarget.classList.add('is-book-opening');
            setTimeout(function () {
                window.location.href = dest.href;
            }, 190);
            return;
        }

        if (!supportsViewTransitions) {
            const mainEl = document.getElementById('main-content');
            if (mainEl) {
                e.preventDefault();
                mainEl.classList.add('is-page-leaving');
                setTimeout(function () {
                    window.location.href = dest.href;
                }, 130);
            }
        }
    });

    // 3. Staggered Reveal + Dashboard Stat Count-Up + Stamp Fallback
    document.addEventListener('DOMContentLoaded', function () {
        if (!isMotionDisabled()) {
            const groups = [
                document.querySelectorAll('.lms-book-card'),
                document.querySelectorAll('.lms-bento-item'),
                document.querySelectorAll('.lms-shelf-card'),
                document.querySelectorAll('.lms-timeline-item'),
            ];
            groups.forEach(function (nodeList) {
                nodeList.forEach(function (el, idx) {
                    if (idx < 12) {
                        el.style.setProperty('--lms-stagger-delay', Math.min(idx * 24, 140) + 'ms');
                        el.classList.add('lms-stagger');
                    }
                });
            });
        }

        document.querySelectorAll('[data-countup]').forEach(function (el) {
            const rawTarget = el.getAttribute('data-countup') || '0';
            const target = parseFloat(rawTarget);
            if (Number.isNaN(target) || isMotionDisabled() || target === 0) return;

            const prefix = el.getAttribute('data-prefix') || '';
            const suffix = el.getAttribute('data-suffix') || '';
            const decimals = rawTarget.includes('.') ? (rawTarget.split('.')[1] || '').length : 0;
            const duration = 320;
            const start = performance.now();

            el.style.fontVariantNumeric = 'tabular-nums';

            function step(now) {
                const progress = Math.min(1, (now - start) / duration);
                const eased = 1 - Math.pow(1 - progress, 3);
                const val = target * eased;
                const formatted = decimals > 0 ? val.toFixed(decimals) : Math.round(val).toString();
                el.textContent = prefix + formatted + suffix;
                if (progress < 1 && !isMotionDisabled()) {
                    requestAnimationFrame(step);
                } else {
                    el.textContent = prefix + (decimals > 0 ? target.toFixed(decimals) : String(Math.round(target))) + suffix;
                }
            }

            requestAnimationFrame(step);
        });
    });
})();
