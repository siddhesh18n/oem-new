/* Track Order page — lightweight, status-driven frontend animations. */

(function () {
    'use strict';

    var page = document.querySelector('.to-page[data-track-order]');
    if (!page) {
        return;
    }

    var card = page.querySelector('.to-card');
    if (!card) {
        return;
    }

    var statusKey = card.getAttribute('data-status-key') || '';
    var orderNumber = card.getAttribute('data-order-number') || statusKey;
    var storageKey = 'tab-track-order-status:' + orderNumber;
    var previousStatus = null;

    try {
        previousStatus = window.sessionStorage.getItem(storageKey);
    } catch (error) {
        previousStatus = null;
    }

    var statusChanged = previousStatus !== null && previousStatus !== statusKey;

    try {
        window.sessionStorage.setItem(storageKey, statusKey);
    } catch (error) {
        /* Storage can be unavailable in private browsing; animation still works. */
    }

    if (!statusChanged && previousStatus !== null) {
        page.classList.add('to-no-replay');
    }

    var steps = Array.prototype.slice.call(page.querySelectorAll('.to-step'));
    var currentStep = page.querySelector('.to-step.is-current.is-done') ||
        page.querySelector('.to-step.is-current');

    if (statusChanged && currentStep) {
        currentStep.classList.add('is-newly-completed');
    }

    var timeline = page.querySelector('.to-timeline');
    var vehicle = page.querySelector('.to-journey-vehicle');
    var firstMarker = steps.length ? steps[0].querySelector('.to-marker') : null;
    var currentMarker = currentStep ? currentStep.querySelector('.to-marker') : null;

    function markerPosition(marker) {
        if (!marker || !timeline) {
            return null;
        }

        var timelineRect = timeline.getBoundingClientRect();
        var markerRect = marker.getBoundingClientRect();

        return {
            x: markerRect.left - timelineRect.left + (markerRect.width / 2),
            y: markerRect.top - timelineRect.top + (markerRect.height / 2)
        };
    }

    function placeVehicle(marker) {
        var position = markerPosition(marker);
        if (!vehicle || !position) {
            return;
        }

        vehicle.style.setProperty('--to-vehicle-x', position.x + 'px');
        vehicle.style.setProperty('--to-vehicle-y', position.y + 'px');
    }

    if (vehicle && firstMarker && currentMarker) {
        placeVehicle(firstMarker);

        window.addEventListener('resize', function () {
            placeVehicle(currentMarker);
        }, { passive: true });
    }

    var isMobile = window.matchMedia &&
        window.matchMedia('(max-width: 767.98px)').matches;

    if (isMobile && 'IntersectionObserver' in window) {
        var observer = new window.IntersectionObserver(function (entries) {
            entries.forEach(function (entry) {
                if (entry.isIntersecting) {
                    entry.target.classList.add('is-visible');
                    observer.unobserve(entry.target);
                }
            });
        }, { threshold: 0.25 });

        steps.forEach(function (step) {
            observer.observe(step);
        });
    } else {
        steps.forEach(function (step) {
            step.classList.add('is-visible');
        });
    }

    var copyButton = page.querySelector('[data-copy-tracking]');

    function fallbackCopy(text, onSuccess) {
        var textarea = document.createElement('textarea');
        textarea.value = text;
        textarea.setAttribute('readonly', '');
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.select();

        try {
            document.execCommand('copy');
            onSuccess();
        } catch (error) {
            /* Copy is best-effort; no UI change on failure. */
        }

        document.body.removeChild(textarea);
    }

    if (copyButton) {
        copyButton.addEventListener('click', function () {
            var item = copyButton.closest('.to-info-item');
            var valueNode = item ? item.querySelector('.to-copy-value') : null;
            var text = valueNode ? valueNode.textContent.trim() : '';

            if (!text) {
                return;
            }

            function showCopied() {
                copyButton.classList.add('is-copied');
                window.setTimeout(function () {
                    copyButton.classList.remove('is-copied');
                }, 1400);
            }

            if (navigator.clipboard && navigator.clipboard.writeText) {
                navigator.clipboard.writeText(text).then(showCopied).catch(function () {
                    fallbackCopy(text, showCopied);
                });
            } else {
                fallbackCopy(text, showCopied);
            }
        });
    }

    /* Let the skeleton paint for one frame, then reveal the real server-rendered state. */
    window.requestAnimationFrame(function () {
        page.classList.remove('is-loading');

        window.requestAnimationFrame(function () {
            page.classList.add('is-ready');

            window.requestAnimationFrame(function () {
                placeVehicle(currentMarker);
            });
        });
    });
})();
