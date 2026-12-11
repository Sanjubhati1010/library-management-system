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

        // 4. Accessible client-side Toast helper (aria-live container)
        window.lmsToast = function (message, variant) {
            const container = document.getElementById('lmsToastContainer');
            if (!container || !message) return;
            const kind = variant === 'error' ? 'danger' : (variant || 'info');
            const iconClass = kind === 'danger'
                ? 'bi-exclamation-triangle-fill text-danger'
                : (kind === 'warning'
                    ? 'bi-exclamation-circle-fill text-warning'
                    : (kind === 'success'
                        ? 'bi-check-circle-fill text-success'
                        : 'bi-info-circle-fill text-primary'));
            const toastEl = document.createElement('div');
            toastEl.className = `toast lms-toast lms-toast-${kind}`;
            toastEl.setAttribute('role', kind === 'danger' ? 'alert' : 'status');
            toastEl.setAttribute('aria-live', kind === 'danger' ? 'assertive' : 'polite');
            toastEl.setAttribute('aria-atomic', 'true');
            toastEl.setAttribute('data-bs-delay', '4500');
            toastEl.innerHTML = `
                <div class="toast-header bg-transparent border-bottom">
                    <i class="bi ${iconClass} me-2"></i>
                    <strong class="me-auto font-serif small">LibraryHub</strong>
                    <small class="lms-mono text-body-secondary">now</small>
                    <button type="button" class="btn-close" data-bs-dismiss="toast" aria-label="Close"></button>
                </div>
                <div class="toast-body small"></div>
            `;
            toastEl.querySelector('.toast-body').textContent = message;
            container.appendChild(toastEl);
            if (typeof bootstrap !== 'undefined' && bootstrap.Toast) {
                bootstrap.Toast.getOrCreateInstance(toastEl).show();
            } else {
                toastEl.classList.add('show');
            }
            toastEl.addEventListener('hidden.bs.toast', function () {
                toastEl.remove();
            });
        };

        // 5. Auto-populate data-label attributes on responsive tables for mobile card rendering
        document.querySelectorAll('.lms-table:not(.lms-schedule-grid)').forEach(function (table) {
            const headers = Array.from(table.querySelectorAll('thead th')).map(function (th) {
                return (th.textContent || '').trim();
            });
            if (!headers.length) return;
            table.querySelectorAll('tbody tr').forEach(function (row) {
                const cells = Array.from(row.children).filter(function (el) {
                    return el.tagName === 'TD' || el.tagName === 'TH';
                });
                cells.forEach(function (cell, idx) {
                    if (!cell.hasAttribute('colspan') && !cell.hasAttribute('data-label') && headers[idx]) {
                        cell.setAttribute('data-label', headers[idx]);
                    }
                });
            });
        });

        // 6. Keyboard arrow navigation inside staff sidebar drawers
        const sidebarNav = document.querySelector('#lmsSidebar .lms-drawer-nav');
        if (sidebarNav) {
            sidebarNav.addEventListener('keydown', function (e) {
                const links = Array.from(sidebarNav.querySelectorAll('.lms-drawer-link'));
                const currentIdx = links.indexOf(document.activeElement);
                if (currentIdx === -1) return;
                if (e.key === 'ArrowDown') {
                    e.preventDefault();
                    links[(currentIdx + 1) % links.length].focus();
                } else if (e.key === 'ArrowUp') {
                    e.preventDefault();
                    links[(currentIdx - 1 + links.length) % links.length].focus();
                } else if (e.key === 'Home') {
                    e.preventDefault();
                    links[0].focus();
                } else if (e.key === 'End') {
                    e.preventDefault();
                    links[links.length - 1].focus();
                }
            });
        }

        // 7. Confirmation modal for destructive / high-impact actions
        const confirmModalEl = document.getElementById('lmsConfirmModal');
        const confirmTitleEl = document.getElementById('lmsConfirmTitle');
        const confirmMsgEl = document.getElementById('lmsConfirmMessage');
        const confirmAcceptBtn = document.getElementById('lmsConfirmAcceptBtn');
        let pendingConfirmForm = null;
        let pendingConfirmHref = null;

        function openConfirmModal(options, onConfirm) {
            const message = options.message || 'Are you sure you want to continue?';
            const title = options.title || 'Confirm Action';
            const label = options.label || 'Confirm';
            const variant = options.variant || 'danger';

            if (!confirmModalEl || typeof bootstrap === 'undefined' || !bootstrap.Modal) {
                if (window.confirm(message)) onConfirm();
                return;
            }
            if (confirmTitleEl) {
                confirmTitleEl.innerHTML = `<i class="bi bi-exclamation-triangle text-${variant === 'warning' ? 'warning' : 'danger'} me-2"></i>`;
                confirmTitleEl.appendChild(document.createTextNode(title));
            }
            if (confirmMsgEl) confirmMsgEl.textContent = message;
            if (confirmAcceptBtn) {
                confirmAcceptBtn.textContent = label;
                confirmAcceptBtn.className = `btn btn-${variant} btn-sm px-4`;
            }
            pendingConfirmForm = options.form || null;
            pendingConfirmHref = options.href || null;
            bootstrap.Modal.getOrCreateInstance(confirmModalEl).show();
        }

        if (confirmAcceptBtn) {
            confirmAcceptBtn.addEventListener('click', function () {
                const form = pendingConfirmForm;
                const href = pendingConfirmHref;
                pendingConfirmForm = null;
                pendingConfirmHref = null;
                const inst = confirmModalEl ? bootstrap.Modal.getInstance(confirmModalEl) : null;
                if (inst) inst.hide();
                if (form) {
                    form.dataset.lmsConfirmed = '1';
                    if (typeof form.requestSubmit === 'function') {
                        form.requestSubmit();
                    } else {
                        form.submit();
                    }
                } else if (href) {
                    window.location.href = href;
                }
            });
        }

        document.addEventListener('click', function (e) {
            const link = e.target.closest('a[data-lms-confirm]');
            if (!link) return;
            e.preventDefault();
            openConfirmModal({
                title: link.getAttribute('data-lms-confirm-title') || 'Confirm Action',
                message: link.getAttribute('data-lms-confirm'),
                label: link.getAttribute('data-lms-confirm-label') || 'Confirm',
                variant: link.getAttribute('data-lms-confirm-variant') || 'danger',
                href: link.getAttribute('href'),
            });
        });

        // 8. Double-submit + loading spinner + confirmation guard on POST forms
        function resetSubmittingForms() {
            document.querySelectorAll('form[data-submitting="1"]').forEach(function (form) {
                delete form.dataset.submitting;
                form.querySelectorAll('[data-submit-locked="1"]').forEach(function (btn) {
                    btn.disabled = false;
                    if (btn.dataset.originalHtml) {
                        btn.innerHTML = btn.dataset.originalHtml;
                        delete btn.dataset.originalHtml;
                    }
                    delete btn.dataset.submitLocked;
                });
            });
        }

        window.addEventListener('pageshow', resetSubmittingForms);

        document.addEventListener('submit', function (e) {
            const form = e.target;
            if (!form || form.tagName !== 'FORM') return;
            const confirmMsg = form.getAttribute('data-lms-confirm');
            if (confirmMsg && form.dataset.lmsConfirmed !== '1') {
                e.preventDefault();
                openConfirmModal({
                    title: form.getAttribute('data-lms-confirm-title') || 'Confirm Action',
                    message: confirmMsg,
                    label: form.getAttribute('data-lms-confirm-label') || 'Confirm',
                    variant: form.getAttribute('data-lms-confirm-variant') || 'danger',
                    form: form,
                });
                return;
            }
            delete form.dataset.lmsConfirmed;

            const method = (form.getAttribute('method') || 'GET').toUpperCase();
            if (method !== 'POST') return;
            if (e.defaultPrevented) return;
            if (form.hasAttribute('data-allow-resubmit')) return;
            if (form.id === 'askBookForm' || form.id === 'generateInsightForm' || form.id === 'lmsChatbotForm') return;

            if (form.dataset.submitting === '1') {
                e.preventDefault();
                return;
            }
            form.dataset.submitting = '1';

            const submitter = e.submitter || form.querySelector('button[type="submit"], input[type="submit"]');
            if (submitter && !submitter.disabled) {
                // Defer disabling until after browser serializes submitter name/value
                setTimeout(function () {
                    if (form.dataset.submitting === '1') {
                        submitter.dataset.submitLocked = '1';
                        if (submitter.tagName === 'BUTTON' && !submitter.dataset.originalHtml) {
                            submitter.dataset.originalHtml = submitter.innerHTML;
                            submitter.innerHTML = '<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>Working...';
                        }
                        submitter.disabled = true;
                    }
                }, 0);
            }
        });
    });
})();
