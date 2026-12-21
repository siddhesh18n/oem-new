/* Hero banner slider — previous / next controls for the homepage hero. */
(function () {
    'use strict';

    var slider = document.querySelector('.hero-slider');
    if (!slider) {
        return;
    }

    var slides = Array.prototype.slice.call(slider.querySelectorAll('.hero-slide'));
    var prevBtn = slider.querySelector('.slider-btn.prev');
    var nextBtn = slider.querySelector('.slider-btn.next');

    if (slides.length === 0) {
        return;
    }

    if (slides.length < 2) {
        if (prevBtn) {
            prevBtn.hidden = true;
        }
        if (nextBtn) {
            nextBtn.hidden = true;
        }
        return;
    }

    var current = slides.findIndex(function (slide) {
        return slide.classList.contains('active');
    });
    if (current < 0) {
        current = 0;
        slides[0].classList.add('active');
    }

    function showSlide(index) {
        slides[current].classList.remove('active');
        current = (index + slides.length) % slides.length;
        slides[current].classList.add('active');
    }

    if (prevBtn) {
        prevBtn.addEventListener('click', function () {
            showSlide(current - 1);
        });
    }

    if (nextBtn) {
        nextBtn.addEventListener('click', function () {
            showSlide(current + 1);
        });
    }

    // Arrow keys work while the slider (or anything inside it) has focus.
    slider.addEventListener('keydown', function (event) {
        if (event.key === 'ArrowLeft') {
            showSlide(current - 1);
        } else if (event.key === 'ArrowRight') {
            showSlide(current + 1);
        }
    });
})();
