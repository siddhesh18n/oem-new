// Enhanced Validation JavaScript

// Comprehensive form validation system
class FormValidator {
    constructor(formId) {
        this.form = $(`#${formId}`);
        this.fields = {};
        this.init();
    }
    
    init() {
        this.setupFieldValidators();
        this.setupFormSubmission();
    }
    
    setupFieldValidators() {
        // Email validation
        this.addValidator('email', this.validateEmail.bind(this));
        
        // Password validation
        this.addValidator('password', this.validatePassword.bind(this));
        
        // Phone validation
        this.addValidator('phone', this.validatePhone.bind(this));
        
        // Name validation
        this.addValidator(['first_name', 'last_name'], this.validateName.bind(this));
        
        // Address validation
        this.addValidator('shipping_address', this.validateAddress.bind(this));
    }
    
    addValidator(fieldNames, validator) {
        if (Array.isArray(fieldNames)) {
            fieldNames.forEach(name => this.fields[name] = validator);
        } else {
            this.fields[fieldNames] = validator;
        }
    }
    
    setupFormSubmission() {
        this.form.on('submit', (e) => {
            if (!this.validateForm()) {
                e.preventDefault();
                this.showFormErrors();
            }
        });
    }
    
    validateForm() {
        let isValid = true;
        
        for (const [fieldName, validator] of Object.entries(this.fields)) {
            const field = this.form.find(`[name="${fieldName}"]`);
            if (field.length) {
                const value = field.val();
                const result = validator(value, field);
                
                if (!result.isValid) {
                    this.markFieldInvalid(field, result.message);
                    isValid = false;
                } else {
                    this.markFieldValid(field);
                }
            }
        }
        
        return isValid;
    }
    
    validateEmail(email) {
        if (!email) {
            return { isValid: false, message: 'Email is required' };
        }
        
        const emailRegex = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
        if (!emailRegex.test(email)) {
            return { isValid: false, message: 'Please enter a valid email address' };
        }
        
        return { isValid: true };
    }
    
    validatePassword(password) {
        if (!password) {
            return { isValid: false, message: 'Password is required' };
        }
        
        if (password.length < 8) {
            return { isValid: false, message: 'Password must be at least 8 characters long' };
        }
        
        if (!/(?=.*[a-z])/.test(password)) {
            return { isValid: false, message: 'Password must contain at least one lowercase letter' };
        }
        
        if (!/(?=.*[A-Z])/.test(password)) {
            return { isValid: false, message: 'Password must contain at least one uppercase letter' };
        }
        
        if (!/(?=.*\d)/.test(password)) {
            return { isValid: false, message: 'Password must contain at least one number' };
        }
        
        return { isValid: true };
    }
    
    validatePhone(phone) {
        if (!phone) {
            return { isValid: false, message: 'Phone number is required' };
        }
        
        const phoneRegex = /^[\+]?[1-9][\d]{0,15}$/;
        const cleanedPhone = phone.replace(/[\s\-\(\)]/g, '');
        
        if (!phoneRegex.test(cleanedPhone)) {
            return { isValid: false, message: 'Please enter a valid phone number' };
        }
        
        return { isValid: true };
    }
    
    validateName(name) {
        if (!name) {
            return { isValid: false, message: 'This field is required' };
        }
        
        if (name.length < 2) {
            return { isValid: false, message: 'Name must be at least 2 characters long' };
        }
        
        const nameRegex = /^[a-zA-Z\s]+$/;
        if (!nameRegex.test(name)) {
            return { isValid: false, message: 'Name can only contain letters and spaces' };
        }
        
        return { isValid: true };
    }
    
    validateAddress(address) {
        if (!address) {
            return { isValid: false, message: 'Address is required' };
        }
        
        if (address.length < 10) {
            return { isValid: false, message: 'Please enter a complete address' };
        }
        
        return { isValid: true };
    }
    
    markFieldInvalid(field, message) {
        field.addClass('is-invalid');
        field.removeClass('is-valid');
        
        let feedback = field.siblings('.invalid-feedback');
        if (feedback.length === 0) {
            feedback = $('<div class="invalid-feedback"></div>').insertAfter(field);
        }
        feedback.text(message);
    }
    
    markFieldValid(field) {
        field.addClass('is-valid');
        field.removeClass('is-invalid');
        field.siblings('.invalid-feedback').remove();
    }
    
    showFormErrors() {
        const firstInvalidField = this.form.find('.is-invalid').first();
        if (firstInvalidField.length) {
            $('html, body').animate({
                scrollTop: firstInvalidField.offset().top - 100
            }, 500);
            firstInvalidField.focus();
        }
    }
}

// Credit Card Validation
class CreditCardValidator {
    static validateCardNumber(number) {
        // Remove spaces and dashes
        const cleaned = number.replace(/[\s\-]/g, '');
        
        // Check if it's all digits
        if (!/^\d+$/.test(cleaned)) {
            return { isValid: false, message: 'Card number must contain only digits' };
        }
        
        // Check length based on card type
        const cardType = this.detectCardType(cleaned);
        let validLength = false;
        
        switch (cardType) {
            case 'visa':
                validLength = cleaned.length === 13 || cleaned.length === 16;
                break;
            case 'mastercard':
                validLength = cleaned.length === 16;
                break;
            case 'amex':
                validLength = cleaned.length === 15;
                break;
            default:
                validLength = cleaned.length >= 13 && cleaned.length <= 19;
        }
        
        if (!validLength) {
            return { isValid: false, message: 'Invalid card number length' };
        }
        
        // Luhn algorithm check
        if (!this.luhnCheck(cleaned)) {
            return { isValid: false, message: 'Invalid card number' };
        }
        
        return { isValid: true, cardType };
    }
    
    static detectCardType(number) {
        const patterns = {
            visa: /^4/,
            mastercard: /^5[1-5]/,
            amex: /^3[47]/,
            discover: /^6(?:011|5)/,
            diners: /^3(?:0[0-5]|[68])/,
            jcb: /^35/
        };
        
        for (const [type, pattern] of Object.entries(patterns)) {
            if (pattern.test(number)) {
                return type;
            }
        }
        
        return 'unknown';
    }
    
    static luhnCheck(number) {
        let sum = 0;
        let isEven = false;
        
        for (let i = number.length - 1; i >= 0; i--) {
            let digit = parseInt(number.charAt(i), 10);
            
            if (isEven) {
                digit *= 2;
                if (digit > 9) {
                    digit -= 9;
                }
            }
            
            sum += digit;
            isEven = !isEven;
        }
        
        return sum % 10 === 0;
    }
    
    static validateExpiryDate(month, year) {
        const currentDate = new Date();
        const currentYear = currentDate.getFullYear();
        const currentMonth = currentDate.getMonth() + 1;
        
        if (month < 1 || month > 12) {
            return { isValid: false, message: 'Invalid expiration month' };
        }
        
        if (year < currentYear) {
            return { isValid: false, message: 'Card has expired' };
        }
        
        if (year === currentYear && month < currentMonth) {
            return { isValid: false, message: 'Card has expired' };
        }
        
        return { isValid: true };
    }
    
    static validateCVV(cvv, cardType) {
        if (!/^\d+$/.test(cvv)) {
            return { isValid: false, message: 'CVV must contain only digits' };
        }
        
        let expectedLength = 3;
        if (cardType === 'amex') {
            expectedLength = 4;
        }
        
        if (cvv.length !== expectedLength) {
            return { isValid: false, message: `CVV must be ${expectedLength} digits` };
        }
        
        return { isValid: true };
    }
}

// Real-time validation for forms
function initializeRealTimeValidation() {
    // Email validation with debouncing
    $('input[type="email"]').on('input', debounce(function() {
        const email = $(this).val();
        const result = new FormValidator().validateEmail(email);
        
        if (!result.isValid) {
            $(this).addClass('is-invalid').removeClass('is-valid');
            $(this).siblings('.invalid-feedback').text(result.message);
        } else {
            $(this).addClass('is-valid').removeClass('is-invalid');
            $(this).siblings('.invalid-feedback').remove();
        }
    }, 500));
    
    // Password strength indicator
    $('input[type="password"]').on('input', function() {
        const password = $(this).val();
        const strength = calculatePasswordStrength(password);
        updatePasswordStrengthUI(strength, $(this));
    });
    
    // Credit card real-time validation
    $('.credit-card-input').on('input', function() {
        validateCreditCardRealTime();
    });
}

function updatePasswordStrengthUI(strength, field) {
    const container = field.closest('.form-group').find('.password-strength-container');
    
    if (container.length === 0) {
        field.after('<div class="password-strength-container mt-2"></div>');
    }
    
    const strengthText = ['Very Weak', 'Weak', 'Fair', 'Good', 'Strong'][strength - 1] || '';
    const strengthClass = ['danger', 'warning', 'info', 'primary', 'success'][strength - 1] || '';
    
    container.html(`
        <div class="progress" style="height: 5px;">
            <div class="progress-bar bg-${strengthClass}" style="width: ${strength * 20}%"></div>
        </div>
        <small class="text-${strengthClass}">${strengthText}</small>
    `);
}

function validateCreditCardRealTime() {
    const cardNumber = $('.card-number').val();
    const expiryMonth = $('.expiry-month').val();
    const expiryYear = $('.expiry-year').val();
    const cvv = $('.cvv').val();
    
    // Validate card number
    if (cardNumber) {
        const result = CreditCardValidator.validateCardNumber(cardNumber);
        updateCardValidationUI('.card-number', result);
        
        // If card type is detected, update UI
        if (result.cardType) {
            $('.card-type').text(result.cardType.toUpperCase());
        }
    }
    
    // Validate expiry date
    if (expiryMonth && expiryYear) {
        const result = CreditCardValidator.validateExpiryDate(parseInt(expiryMonth), parseInt(expiryYear));
        updateCardValidationUI('.expiry-month', result);
        updateCardValidationUI('.expiry-year', result);
    }
    
    // Validate CVV
    if (cvv) {
        const cardType = CreditCardValidator.detectCardType(cardNumber);
        const result = CreditCardValidator.validateCVV(cvv, cardType);
        updateCardValidationUI('.cvv', result);
    }
}

function updateCardValidationUI(selector, result) {
    const field = $(selector);
    
    if (result.isValid) {
        field.addClass('is-valid').removeClass('is-invalid');
        field.siblings('.invalid-feedback').remove();
    } else {
        field.addClass('is-invalid').removeClass('is-valid');
        let feedback = field.siblings('.invalid-feedback');
        if (feedback.length === 0) {
            feedback = $('<div class="invalid-feedback"></div>').insertAfter(field);
        }
        feedback.text(result.message);
    }
}

// Initialize when document is ready
$(document).ready(function() {
    // Initialize form validators
    if ($('#signup-form').length) {
        new FormValidator('signup-form');
    }
    
    if ($('#checkout-form').length) {
        new FormValidator('checkout-form');
    }
    
    if ($('#contact-form').length) {
        new FormValidator('contact-form');
    }
    
    // Initialize real-time validation
    initializeRealTimeValidation();
    
    // Add input masking for better UX
    initializeInputMasking();
});

function initializeInputMasking() {
    // Phone number masking
    $('input[type="tel"]').on('input', function() {
        let value = $(this).val().replace(/\D/g, '');
        if (value.length > 10) {
            value = value.substring(0, 10);
        }
        
        // Format as (XXX) XXX-XXXX
        if (value.length > 6) {
            value = `(${value.substring(0, 3)}) ${value.substring(3, 6)}-${value.substring(6)}`;
        } else if (value.length > 3) {
            value = `(${value.substring(0, 3)}) ${value.substring(3)}`;
        } else if (value.length > 0) {
            value = `(${value}`;
        }
        
        $(this).val(value);
    });
    
    // Credit card number masking
    $('.card-number').on('input', function() {
        let value = $(this).val().replace(/\D/g, '');
        if (value.length > 16) {
            value = value.substring(0, 16);
        }
        
        // Add spaces every 4 digits
        value = value.replace(/(\d{4})/g, '$1 ').trim();
        $(this).val(value);
    });
}

// Export for global access
window.FormValidator = FormValidator;
window.CreditCardValidator = CreditCardValidator;