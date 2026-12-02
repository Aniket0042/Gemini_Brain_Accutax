import React from 'react';

// Small brand marks for the two mail connectors (lucide has no brand icons).
export const GmailIcon = ({ size = 16 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" role="img" aria-label="Gmail">
    <path fill="#4285F4" d="M2 7.2V18a1 1 0 0 0 1 1h3V10.3L2 7.2z" />
    <path fill="#34A853" d="M22 7.2V18a1 1 0 0 1-1 1h-3v-8.7l4-3.1z" />
    <path fill="#FBBC04" d="M18 5.3v5l4-3.1V6a2 2 0 0 0-3.2-1.6L18 5.3z" />
    <path fill="#EA4335" d="M6 10.3V5.3l6 4.5 6-4.5v5L12 14.8 6 10.3z" />
    <path fill="#C5221F" d="M2 6v1.2l4 3.1V5.3L5.2 4.7A2 2 0 0 0 2 6z" />
  </svg>
);

export const OutlookIcon = ({ size = 16 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" role="img" aria-label="Outlook">
    <rect x="9" y="5" width="13" height="14" rx="1.6" fill="#28A8EA" />
    <path d="M9 8.5l6.5 4.2L22 8.5" fill="none" stroke="#0F78D4" strokeWidth="1.2" />
    <rect x="2" y="6.5" width="11" height="11" rx="1.6" fill="#0F6CBD" />
    <ellipse cx="7.5" cy="12" rx="2.6" ry="3" fill="none" stroke="#fff" strokeWidth="1.6" />
  </svg>
);
