'use strict';

// The banking portal: the shared foundation configured for banking. Challenge behaviour stays in src/slots.
module.exports = require('./foundation')(require('./banking'));
