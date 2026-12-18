#!/usr/bin/env node
'use strict';

const { version } = require('../package.json');
const { main } = require('../lib/launcher.js');

main({ version, args: process.argv.slice(2) });
