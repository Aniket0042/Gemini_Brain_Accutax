import React from 'react';
import { Ghost } from 'lucide-react';

/** Switch in the composer: an incognito chat is not saved to history and is deleted when you leave it. */
export const IncognitoToggle = ({ on, onToggle }) => (
  <button
    type="button"
    role="switch"
    aria-checked={on}
    aria-label="Incognito chat"
    className={`incognito-toggle${on ? ' is-on' : ''}`}
    title={on
      ? 'Incognito is on. This chat is not saved and is deleted when you leave it. Click to turn off.'
      : 'Start an incognito chat that is not saved to your history'}
    onClick={onToggle}
  >
    <Ghost size={14} aria-hidden="true" />
    <span>Incognito</span>
  </button>
);
