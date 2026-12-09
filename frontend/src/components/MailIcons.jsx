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

export const SharePointIcon = ({ size = 16 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" role="img" aria-label="SharePoint">
    <circle cx="14.5" cy="7.5" r="5.5" fill="#1B9DA3" />
    <circle cx="17.5" cy="14" r="5" fill="#37C6D0" />
    <circle cx="11.5" cy="18" r="4" fill="#106A6F" />
    <rect x="2" y="6.5" width="11" height="11" rx="1.6" fill="#03787C" />
    <path d="M6 14.6c.5.4 1.1.6 1.7.6.7 0 1.2-.3 1.2-.9 0-.6-.5-.8-1.3-1.1-1-.3-1.9-.7-1.9-1.8 0-1.1 1-1.8 2.2-1.8.7 0 1.3.2 1.7.5" fill="none" stroke="#fff" strokeWidth="1.1" strokeLinecap="round" />
  </svg>
);

export const DriveIcon = ({ size = 16 }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" role="img" aria-label="Google Drive">
    <polygon fill="#0066DA" points="5.2,20 18.8,20 22,14.5 8.4,14.5" />
    <polygon fill="#00AC47" points="8.6,3 2,14.5 5.2,20 11.8,8.6" />
    <polygon fill="#FFBA00" points="8.6,3 15.4,3 22,14.5 15.2,14.5" />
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
