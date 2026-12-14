const js = require('@eslint/js');
const react = require('eslint-plugin-react');
const reactHooks = require('eslint-plugin-react-hooks');
const prettier = require('eslint-config-prettier');

const browserGlobals = {
  URL: 'readonly',
  alert: 'readonly',
  clearInterval: 'readonly',
  clearTimeout: 'readonly',
  console: 'readonly',
  document: 'readonly',
  fetch: 'readonly',
  FormData: 'readonly',
  navigator: 'readonly',
  setInterval: 'readonly',
  setTimeout: 'readonly',
  window: 'readonly',
};

const nodeGlobals = {
  __dirname: 'readonly',
  console: 'readonly',
  module: 'readonly',
  process: 'readonly',
  require: 'readonly',
};

const testGlobals = {
  ...browserGlobals,
  afterEach: 'readonly',
  beforeEach: 'readonly',
};

module.exports = [
  {
    ignores: [
      'node_modules/',
      'bundle.js',
      'bundle.js.map',
      'bundle.js.LICENSE.txt',
      'Chart.min.js',
      'd3.v6.min.js',
      'libs/cloud.min.js',
      '../css/*.map',
      '../vis-dist/**',
      '../node_modules/',
      '*.md',
      'package-lock.json',
    ],
  },
  js.configs.recommended,
  {
    files: ['eslint.config.cjs', 'vitest.config.cjs'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'commonjs',
      globals: nodeGlobals,
    },
  },
  {
    files: ['vite.config.mjs'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: nodeGlobals,
    },
  },
  {
    files: [
      'components/context-filter-bar.js',
      'components/load-posts.js',
      'components/post-item.js',
      'components/post-content-frame.js',
      'libs/post-content-document.js',
      'libs/post-content-frame-size.js',
      'components/posts-list.js',
      'components/tag-tool-widget.js',
      'storages/context-filter-storage.js',
      'storages/posts-storage.js',
      'libs/rsstag_utils.js',
      'libs/source-grouping.js',
      'libs/posts-search.js',
      'storages/posts-search-storage.js',
      'components/posts-search-panel.js',
      'libs/scroll-anchor.js',
    ],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      parserOptions: {
        ecmaFeatures: {
          jsx: true,
        },
      },
      globals: browserGlobals,
    },
    plugins: {
      react,
      'react-hooks': reactHooks,
    },
    settings: {
      react: {
        version: 'detect',
      },
    },
    rules: {
      ...react.configs.recommended.rules,
      ...reactHooks.configs.recommended.rules,
      'react/no-deprecated': 'off',
      'react/prop-types': 'off',
      'react/react-in-jsx-scope': 'off',
    },
  },
  {
    files: [
      'topics-list.js',
      'tasks.js',
      'topics-hierarchy.js',
      'post-canvas.js',
      'libs/post-canvas-viewport.js',
      'libs/post-canvas-summaries.js',
      'libs/post-canvas-grouping.js',
    ],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: browserGlobals,
    },
  },
  {
    files: ['provider-feeds.js', 'post-grouped-snippets.js'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'script',
      globals: browserGlobals,
    },
  },
  {
    files: ['test/**/*.js'],
    languageOptions: {
      ecmaVersion: 'latest',
      sourceType: 'module',
      globals: testGlobals,
    },
  },
  prettier,
];
