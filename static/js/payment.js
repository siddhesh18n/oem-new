// Payment Processing JavaScript

class PaymentProcessor {
    constructor() {
        this.razorpayLoaded = false;
        this.init();
    }
    
    init() {
        this.loadRazorpaySDK();
        this.setupPaymentHandlers();
        this.setupFormValidation();
    }
    
    loadRazorpaySDK() {
        if (typeof Razorpay !== 'undefined') {
            this.razorpayLoaded = true;
            return;
        }
        
        const script = document.createElement('script');
        script.src = 'https://checkout.razorpay.com/v1/checkout.js';
        script.onload = () => {
            this.razorpayLoaded = true;
            console.log('Razorpay SDK loaded successfully');
        };
        script.onerror = () => {
            console.error('Failed to load Razorpay SDK');
            this.showPaymentError('Payment system unavailable. Please try again later.');
        };
        document.head.appendChild(script);
    }
    
    setupPaymentHandlers() {
        // Payment button handler
        $(document).on('click', '.payment-btn', this.handlePayment.bind(this));
        
        // Payment method selection
        $(document).on('change', 'input[name="payment_method"]', this.handlePaymentMethodChange.bind(this));
        
        // Coupon code application
        $(document).on('click', '.apply-coupon', this.applyCoupon.bind(this));
    }
    
    setupFormValidation() {
        // Billing address validation
        $('#billing-address-form').on('submit', this.validateBillingAddress.bind(this));
    }
    
    async handlePayment(e) {
        e.preventDefault();
        
        const button = $(e.target);
        const orderId = button.data('order-id');
        const amount = button.data('amount');
        
        // Validate form before payment
        if (!this.validatePaymentForm()) {
            this.showPaymentError('Please fill all required fields correctly.');
            return;
        }
        
        // Show loading state
        this.setPaymentButtonLoading(button, true);
        
        try {
            if (this.razorpayLoaded) {
                await this.processRazorpayPayment(orderId, amount);
            } else {
                throw new Error('Payment gateway not ready');
            }
        } catch (error) {
            console.error('Payment error:', error);
            this.showPaymentError('Payment processing failed. Please try again.');
        } finally {
            this.setPaymentButtonLoading(button, false);
        }
    }
    
    async processRazorpayPayment(orderId, amount) {
        return new Promise((resolve, reject) => {
            const options = {
                key: window.razorpayKeyId,
                amount: amount,
                currency: 'INR',
                name: 'Timepiece Elegance',
                description: 'Luxury Watch Purchase',
                order_id: orderId,
                handler: (response) => {
                    this.handlePaymentSuccess(response)
                        .then(resolve)
                        .catch(reject);
                },
                prefill: {
                    name: $('#billing-name').val() || '',
                    email: $('#billing-email').val() || '',
                    contact: $('#billing-phone').val() || ''
                },
                theme: {
                    color: '#3498db'
                },
                modal: {
                    ondismiss: () => {
                        this.handlePaymentModalClose();
                        reject(new Error('Payment cancelled by user'));
                    }
                }
            };
            
            const razorpayInstance = new Razorpay(options);
            razorpayInstance.open();
        });
    }
    
    async handlePaymentSuccess(response) {
        try {
            // Verify payment with server
            const verificationResponse = await this.verifyPaymentWithServer(response);
            
            if (verificationResponse.success) {
                this.showPaymentSuccess(verificationResponse.order_number);
                
                // Redirect to success page after a delay
                setTimeout(() => {
                    window.location.href = `/order-success/${verificationResponse.order_number}/`;
                }, 2000);
            } else {
                throw new Error(verificationResponse.message || 'Payment verification failed');
            }
        } catch (error) {
            console.error('Payment verification error:', error);
            throw error;
        }
    }
    
    async verifyPaymentWithServer(paymentData) {
        return new Promise((resolve, reject) => {
            $.ajax({
                url: '/payment/verify/',
                method: 'POST',
                contentType: 'application/json',
                data: JSON.stringify(paymentData),
                success: (data) => {
                    resolve(data);
                },
                error: (xhr, status, error) => {
                    reject(new Error('Server verification failed'));
                }
            });
        });
    }
    
    handlePaymentMethodChange(e) {
        const method = $(e.target).val();
        this.updatePaymentUI(method);
    }
    
    updatePaymentUI(method) {
        // Hide all payment method details
        $('.payment-method-details').hide();
        
        // Show selected payment method details
        $(`#${method}-details`).show();
        
        // Update payment button text
        $('.payment-btn').text(`Pay with ${this.getPaymentMethodName(method)}`);
    }
    
    getPaymentMethodName(method) {
        const names = {
            'razorpay': 'Razorpay',
            'card': 'Credit/Debit Card',
            'netbanking': 'Net Banking',
            'upi': 'UPI'
        };
        return names[method] || method;
    }
    
    async applyCoupon(e) {
        e.preventDefault();
        
        const button = $(e.target);
        const couponCode = $('#coupon-code').val();
        
        if (!couponCode) {
            this.showCouponError('Please enter a coupon code');
            return;
        }
        
        this.setCouponButtonLoading(button, true);
        
        try {
            const result = await this.validateCoupon(couponCode);
            this.applyCouponDiscount(result);
        } catch (error) {
            this.showCouponError(error.message);
        } finally {
            this.setCouponButtonLoading(button, false);
        }
    }
    
    async validateCoupon(couponCode) {
        return new Promise((resolve, reject) => {
            $.ajax({
                url: '/coupon/validate/',
                method: 'POST',
                data: { coupon_code: couponCode },
                success: (data) => {
                    if (data.valid) {
                        resolve(data);
                    } else {
                        reject(new Error(data.message || 'Invalid coupon code'));
                    }
                },
                error: () => {
                    reject(new Error('Failed to validate coupon'));
                }
            });
        });
    }
    
    applyCouponDiscount(couponData) {
        const discountAmount = couponData.discount_amount;
        const discountType = couponData.discount_type;
        
        // Calculate new total
        const currentTotal = this.getCurrentTotal();
        let newTotal = currentTotal;
        
        if (discountType === 'percentage') {
            newTotal = currentTotal * (1 - discountAmount / 100);
        } else if (discountType === 'fixed') {
            newTotal = currentTotal - discountAmount;
        }
        
        // Update UI
        this.updateOrderSummary(currentTotal, newTotal, couponData);
        this.showCouponSuccess(`Coupon applied successfully! Saved ₹${discountAmount}`);
    }
    
    getCurrentTotal() {
        return parseFloat($('.order-total').data('amount'));
    }
    
    updateOrderSummary(oldTotal, newTotal, couponData) {
        // Update discount display
        $('.discount-row').remove();
        $('.order-summary').append(`
            <div class="discount-row d-flex justify-content-between text-success">
                <span>Discount (${couponData.code})</span>
                <span>-₹${couponData.discount_amount}</span>
            </div>
        `);
        
        // Update total
        $('.order-total').text(`₹${newTotal.toFixed(2)}`);
        $('.order-total').data('amount', newTotal);
        
        // Update payment button
        $('.payment-btn').data('amount', newTotal * 100); // Convert to paise
        $('.payment-btn').text(`Pay ₹${newTotal.toFixed(2)}`);
    }
    
    validatePaymentForm() {
        let isValid = true;
        
        // Validate required fields
        $('.payment-required').each(function() {
            const field = $(this);
            if (!field.val().trim()) {
                field.addClass('is-invalid');
                isValid = false;
            } else {
                field.removeClass('is-invalid');
            }
        });
        
        // Validate email
        const email = $('#billing-email').val();
        if (email && !this.isValidEmail(email)) {
            $('#billing-email').addClass('is-invalid');
            isValid = false;
        }
        
        // Validate phone
        const phone = $('#billing-phone').val();
        if (phone && !this.isValidPhone(phone)) {
            $('#billing-phone').addClass('is-invalid');
            isValid = false;
        }
        
        return isValid;
    }
    
    validateBillingAddress(e) {
        const form = $(e.target);
        let isValid = true;
        
        form.find('.billing-field').each(function() {
            if (!$(this).val().trim()) {
                $(this).addClass('is-invalid');
                isValid = false;
            } else {
                $(this).removeClass('is-invalid');
            }
        });
        
        if (!isValid) {
            e.preventDefault();
            this.showPaymentError('Please fill all billing address fields.');
        }
        
        return isValid;
    }
    
    // Utility methods
    isValidEmail(email) {
        const re = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
        return re.test(email);
    }
    
    isValidPhone(phone) {
        const re = /^[\+]?[1-9][\d]{0,15}$/;
        return re.test(phone.replace(/[\s\-\(\)]/g, ''));
    }
    
    setPaymentButtonLoading(button, loading) {
        if (loading) {
            button.prop('disabled', true)
                 .html('<i class="fas fa-spinner fa-spin me-2"></i>Processing...');
        } else {
            button.prop('disabled', false)
                 .html('<i class="fas fa-lock me-2"></i>Pay Now');
        }
    }
    
    setCouponButtonLoading(button, loading) {
        if (loading) {
            button.prop('disabled', true)
                 .html('<i class="fas fa-spinner fa-spin me-2"></i>Applying...');
        } else {
            button.prop('disabled', false)
                 .html('Apply Coupon');
        }
    }
    
    showPaymentError(message) {
        this.showAlert(message, 'danger');
    }
    
    showPaymentSuccess(orderNumber) {
        this.showAlert(`Payment successful! Order #${orderNumber} has been confirmed.`, 'success');
    }
    
    showCouponError(message) {
        $('#coupon-message').html(`
            <div class="alert alert-danger alert-dismissible fade show" role="alert">
                <i class="fas fa-exclamation-circle me-2"></i>${message}
                <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
            </div>
        `);
    }
    
    showCouponSuccess(message) {
        $('#coupon-message').html(`
            <div class="alert alert-success alert-dismissible fade show" role="alert">
                <i class="fas fa-check-circle me-2"></i>${message}
                <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
            </div>
        `);
    }
    
    showAlert(message, type) {
        const alert = $(`
            <div class="alert alert-${type} alert-dismissible fade show" role="alert">
                <i class="fas ${this.getAlertIcon(type)} me-2"></i>${message}
                <button type="button" class="btn-close" data-bs-dismiss="alert"></button>
            </div>
        `);
        
        $('#payment-alerts').html(alert);
        
        // Auto-dismiss after 5 seconds
        setTimeout(() => {
            alert.alert('close');
        }, 5000);
    }
    
    getAlertIcon(type) {
        const icons = {
            'success': 'fa-check-circle',
            'danger': 'fa-exclamation-circle',
            'warning': 'fa-exclamation-triangle',
            'info': 'fa-info-circle'
        };
        return icons[type] || 'fa-info-circle';
    }
    
    handlePaymentModalClose() {
        console.log('Payment modal was closed by user');
        // You can add any cleanup or user feedback here
    }
}

// Additional payment utilities
const PaymentUtils = {
    formatAmount(amount) {
        return new Intl.NumberFormat('en-IN', {
            style: 'currency',
            currency: 'INR'
        }).format(amount);
    },
    
    formatAmountInPaise(amount) {
        return Math.round(amount * 100);
    },
    
    formatAmountFromPaise(paise) {
        return paise / 100;
    },
    
    validateCardExpiry(month, year) {
        const currentDate = new Date();
        const currentYear = currentDate.getFullYear();
        const currentMonth = currentDate.getMonth() + 1;
        
        if (month < 1 || month > 12) return false;
        if (year < currentYear) return false;
        if (year === currentYear && month < currentMonth) return false;
        
        return true;
    },
    
    maskCardNumber(number) {
        if (!number) return '';
        const visibleDigits = 4;
        const masked = number.slice(-visibleDigits).padStart(number.length, '*');
        return masked.replace(/(.{4})/g, '$1 ').trim();
    },
    
    generateTransactionId() {
        return 'TXN' + Date.now() + Math.random().toString(36).substr(2, 9).toUpperCase();
    }
};

// Initialize payment processor when document is ready
$(document).ready(function() {
    window.paymentProcessor = new PaymentProcessor();
    
    // Initialize payment method UI
    const initialMethod = $('input[name="payment_method"]:checked').val();
    if (initialMethod) {
        window.paymentProcessor.updatePaymentUI(initialMethod);
    }
});

// Export for global access
window.PaymentProcessor = PaymentProcessor;
window.PaymentUtils = PaymentUtils;