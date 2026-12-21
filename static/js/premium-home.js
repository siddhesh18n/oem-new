/* ============================================
   OWNEATMART - Premium Homepage Interactions
   GSAP + Swiper + Micro-interactions
   ============================================ */

document.addEventListener('DOMContentLoaded', function() {
  'use strict';

  // ── Preloader ──
  const preloader = document.querySelector('.ph-preloader');
  if (preloader) {
    window.addEventListener('load', function() {
      setTimeout(function() {
        preloader.classList.add('hidden');
      }, 500);
    });
  }

  // ── Scroll Reveal ──
  function initScrollReveal() {
    const reveals = document.querySelectorAll('.ph-reveal, .ph-reveal-left, .ph-reveal-right');
    
    const observer = new IntersectionObserver(function(entries) {
      entries.forEach(function(entry) {
        if (entry.isIntersecting) {
          entry.target.classList.add('revealed');
          observer.unobserve(entry.target);
        }
      });
    }, {
      threshold: 0.1,
      rootMargin: '0px 0px -50px 0px'
    });

    reveals.forEach(function(el) {
      observer.observe(el);
    });
  }

  // ── Smooth Scroll ──
  function initSmoothScroll() {
    document.querySelectorAll('a[href^="#"]').forEach(function(anchor) {
      anchor.addEventListener('click', function(e) {
        e.preventDefault();
        const target = document.querySelector(this.getAttribute('href'));
        if (target) {
          target.scrollIntoView({
            behavior: 'smooth',
            block: 'start'
          });
        }
      });
    });
  }

  // ── Back to Top ──
  function initBackToTop() {
    const btn = document.querySelector('.ph-back-to-top');
    if (!btn) return;

    window.addEventListener('scroll', function() {
      if (window.scrollY > 500) {
        btn.classList.add('visible');
      } else {
        btn.classList.remove('visible');
      }
    });

    btn.addEventListener('click', function() {
      window.scrollTo({
        top: 0,
        behavior: 'smooth'
      });
    });
  }

  // ── Floating Action Button ──
  function initFAB() {
    const fab = document.querySelector('.ph-fab');
    if (!fab) return;

    window.addEventListener('scroll', function() {
      if (window.scrollY > 300) {
        fab.classList.add('visible');
      } else {
        fab.classList.remove('visible');
      }
    });
  }

  // ── Parallax Effect ──
  function initParallax() {
    const parallaxElements = document.querySelectorAll('.ph-parallax');
    
    window.addEventListener('scroll', function() {
      const scrolled = window.scrollY;
      
      parallaxElements.forEach(function(el) {
        const speed = el.dataset.speed || 0.5;
        const yPos = -(scrolled * speed);
        el.style.transform = 'translateY(' + yPos + 'px)';
      });
    });
  }

  // ── Product Card Hover Effects ──
  function initProductHover() {
    const cards = document.querySelectorAll('.ph-product-card');
    
    cards.forEach(function(card) {
      const img = card.querySelector('.ph-product-image img');
      const hoverImg = card.querySelector('.ph-product-hover-img');
      
      if (img && hoverImg) {
        card.addEventListener('mouseenter', function() {
          img.style.opacity = '0';
          hoverImg.style.opacity = '1';
        });
        
        card.addEventListener('mouseleave', function() {
          img.style.opacity = '1';
          hoverImg.style.opacity = '0';
        });
      }
    });
  }

  // ── Color Swatch Selection ──
  function initColorSwatches() {
    const swatches = document.querySelectorAll('.ph-color-dot');
    
    swatches.forEach(function(swatch) {
      swatch.addEventListener('click', function(e) {
        e.preventDefault();
        e.stopPropagation();
        
        const parent = this.closest('.ph-product-colors');
        if (parent) {
          parent.querySelectorAll('.ph-color-dot').forEach(function(s) {
            s.classList.remove('active');
          });
        }
        this.classList.add('active');
      });
    });
  }

  // ── Wishlist Toggle ──
  function initWishlist() {
    const wishlistBtns = document.querySelectorAll('.ph-product-action-btn[data-action="wishlist"]');
    
    wishlistBtns.forEach(function(btn) {
      btn.addEventListener('click', function(e) {
        e.preventDefault();
        e.stopPropagation();
        
        this.classList.toggle('active');
        
        const icon = this.querySelector('i');
        if (icon) {
          if (this.classList.contains('active')) {
            icon.classList.remove('far');
            icon.classList.add('fas');
            showToast('Added to wishlist');
          } else {
            icon.classList.remove('fas');
            icon.classList.add('far');
            showToast('Removed from wishlist');
          }
        }
      });
    });
  }

  // ── Quick View Modal ──
  function initQuickView() {
    const modal = document.querySelector('.ph-modal-overlay');
    const closeBtn = document.querySelector('.ph-modal-close');
    const quickViewBtns = document.querySelectorAll('.ph-product-action-btn[data-action="quickview"]');
    
    if (!modal) return;

    quickViewBtns.forEach(function(btn) {
      btn.addEventListener('click', function(e) {
        e.preventDefault();
        e.stopPropagation();
        
        const productId = this.closest('.ph-product-card').dataset.productId;
        
        // Fetch product details
        fetch('/api/product/' + productId + '/')
          .then(function(r) { return r.json(); })
          .then(function(data) {
            // Populate modal
            modal.querySelector('.ph-modal-body').innerHTML = generateQuickViewHTML(data);
            modal.classList.add('active');
          })
          .catch(function() {
            showToast('Failed to load product details', 'error');
          });
      });
    });

    if (closeBtn) {
      closeBtn.addEventListener('click', function() {
        modal.classList.remove('active');
      });
    }

    modal.addEventListener('click', function(e) {
      if (e.target === modal) {
        modal.classList.remove('active');
      }
    });
  }

  function generateQuickViewHTML(data) {
    return '<div class="ph-quick-view">' +
      '<div class="ph-quick-view-image">' +
        '<img src="' + data.image + '" alt="' + data.name + '">' +
      '</div>' +
      '<div class="ph-quick-view-info">' +
        '<div class="ph-product-brand">' + data.brand + '</div>' +
        '<h3 class="ph-quick-view-name">' + data.name + '</h3>' +
        '<div class="ph-product-price-row">' +
          '<span class="ph-product-price">₹' + data.price + '</span>' +
          (data.mrp > data.price ? '<span class="ph-product-mrp">₹' + data.mrp + '</span>' : '') +
        '</div>' +
        '<a href="/product/' + data.id + '/" class="ph-btn ph-btn-primary" style="margin-top:20px;width:100%;justify-content:center;">View Product</a>' +
      '</div>' +
    '</div>';
  }

  // ── Toast Notification ──
  function showToast(message, type) {
    type = type || 'success';
    
    let toast = document.querySelector('.ph-toast');
    if (!toast) {
      toast = document.createElement('div');
      toast.className = 'ph-toast';
      document.body.appendChild(toast);
    }
    
    toast.textContent = message;
    toast.classList.add('show');
    
    setTimeout(function() {
      toast.classList.remove('show');
    }, 3000);
  }

  // ── Brand Slider (Infinite Scroll) ──
  function initBrandSlider() {
    const track = document.querySelector('.ph-brands-track');
    if (!track) return;
    
    // Clone items for infinite scroll
    const items = track.querySelectorAll('.ph-brand-item');
    items.forEach(function(item) {
      const clone = item.cloneNode(true);
      track.appendChild(clone);
    });
  }

  // ── Lazy Loading Images ──
  function initLazyLoading() {
    const lazyImages = document.querySelectorAll('.ph-lazy');
    
    const imageObserver = new IntersectionObserver(function(entries) {
      entries.forEach(function(entry) {
        if (entry.isIntersecting) {
          const img = entry.target;
          if (img.dataset.src) {
            img.src = img.dataset.src;
            img.classList.add('loaded');
          }
          imageObserver.unobserve(img);
        }
      });
    });

    lazyImages.forEach(function(img) {
      imageObserver.observe(img);
    });
  }

  // ── Counter Animation ──
  function initCounters() {
    const counters = document.querySelectorAll('.ph-counter');
    
    const counterObserver = new IntersectionObserver(function(entries) {
      entries.forEach(function(entry) {
        if (entry.isIntersecting) {
          const counter = entry.target;
          const target = parseInt(counter.dataset.target);
          const duration = 2000;
          const start = 0;
          const increment = target / (duration / 16);
          
          let current = start;
          const timer = setInterval(function() {
            current += increment;
            if (current >= target) {
              counter.textContent = target.toLocaleString();
              clearInterval(timer);
            } else {
              counter.textContent = Math.floor(current).toLocaleString();
            }
          }, 16);
          
          counterObserver.unobserve(counter);
        }
      });
    }, { threshold: 0.5 });

    counters.forEach(function(counter) {
      counterObserver.observe(counter);
    });
  }

  // ── Ripple Effect ──
  function initRipple() {
    const buttons = document.querySelectorAll('.ph-ripple');
    
    buttons.forEach(function(btn) {
      btn.addEventListener('click', function(e) {
        const rect = this.getBoundingClientRect();
        const x = e.clientX - rect.left;
        const y = e.clientY - rect.top;
        
        const ripple = document.createElement('span');
        ripple.style.cssText = 'position:absolute;width:0;height:0;background:rgba(255,255,255,0.3);border-radius:50%;transform:translate(-50%,-50%);pointer-events:none;left:' + x + 'px;top:' + y + 'px;';
        
        this.appendChild(ripple);
        
        setTimeout(function() {
          ripple.style.width = '300px';
          ripple.style.height = '300px';
          ripple.style.opacity = '0';
        }, 10);
        
        setTimeout(function() {
          ripple.remove();
        }, 600);
      });
    });
  }

  // ── Swiper Initialization ──
  function initSwipers() {
    // Products Swiper
    const productsSwiper = document.querySelector('.ph-products-swiper');
    if (productsSwiper && typeof Swiper !== 'undefined') {
      new Swiper(productsSwiper, {
        slidesPerView: 2,
        spaceBetween: 16,
        pagination: {
          el: '.swiper-pagination',
          clickable: true,
        },
        navigation: {
          nextEl: '.swiper-button-next',
          prevEl: '.swiper-button-prev',
        },
        breakpoints: {
          576: {
            slidesPerView: 2,
            spaceBetween: 20,
          },
          768: {
            slidesPerView: 3,
            spaceBetween: 24,
          },
          992: {
            slidesPerView: 4,
            spaceBetween: 24,
          },
        },
      });
    }

    // Hero Banner Slider (Admin Banners)
    const heroSwiper = document.querySelector('.ph-hero-slider .swiper');
    if (heroSwiper && typeof Swiper !== 'undefined') {
      const slideCount = heroSwiper.querySelectorAll('.swiper-slide').length;
      new Swiper(heroSwiper, {
        loop: slideCount > 1,
        speed: 900,
        effect: 'fade',
        fadeEffect: { crossFade: true },
        autoplay: slideCount > 1 ? { delay: 5500, disableOnInteraction: false } : false,
        navigation: {
          nextEl: '.hero-swiper-next',
          prevEl: '.hero-swiper-prev',
        },
      });
    }

    // Featured Swiper
    const featuredSwiper = document.querySelector('.ph-featured-swiper');
    if (featuredSwiper && typeof Swiper !== 'undefined') {
      new Swiper(featuredSwiper, {
        slidesPerView: 1,
        spaceBetween: 24,
        pagination: {
          el: '.swiper-pagination',
          clickable: true,
        },
        navigation: {
          nextEl: '.swiper-button-next',
          prevEl: '.swiper-button-prev',
        },
        breakpoints: {
          768: {
            slidesPerView: 2,
          },
          1200: {
            slidesPerView: 3,
          },
        },
      });
    }
  }

  // ── GSAP Animations (if available) ──
  function initGSAPAnimations() {
    if (typeof gsap === 'undefined') return;
    
    // Register ScrollTrigger
    if (typeof ScrollTrigger !== 'undefined') {
      gsap.registerPlugin(ScrollTrigger);
    }
    
    // Hero animations (static hero only — not the admin banner slider)
    if (!document.querySelector('.ph-hero-slider')) {
      gsap.from('.ph-hero-badge', {
        duration: 0.8,
        y: 30,
        opacity: 0,
        delay: 0.2,
        ease: 'power3.out'
      });

      gsap.from('.ph-hero-title', {
        duration: 1,
        y: 50,
        opacity: 0,
        delay: 0.4,
        ease: 'power3.out'
      });

      gsap.from('.ph-hero-subtitle', {
        duration: 1,
        y: 30,
        opacity: 0,
        delay: 0.6,
        ease: 'power3.out'
      });

      gsap.from('.ph-hero-buttons', {
        duration: 0.8,
        y: 30,
        opacity: 0,
        delay: 0.8,
        ease: 'power3.out'
      });

      // Floating cards
      gsap.from('.ph-hero-float', {
        duration: 1.2,
        scale: 0.8,
        opacity: 0,
        stagger: 0.2,
        delay: 1,
        ease: 'back.out(1.7)'
      });
    }
  }

  // ── Initialize All ──
  initScrollReveal();
  initSmoothScroll();
  initBackToTop();
  initFAB();
  initParallax();
  initProductHover();
  initColorSwatches();
  initWishlist();
  initQuickView();
  initBrandSlider();
  initLazyLoading();
  initCounters();
  initRipple();
  initSwipers();
  initGSAPAnimations();

  // ── Expose showToast globally ──
  window.showToast = showToast;
});

// ── Quick Add to Cart (Global) ──
function handleQuickAddFromCard(productId, btn) {
  if (typeof window.WatchStore !== 'undefined' && window.WatchStore.showToast) {
    window.WatchStore.showToast('Opening product page...', 'info');
  }
  
  // Redirect to product page
  window.location.href = '/product/' + productId + '/';
}
