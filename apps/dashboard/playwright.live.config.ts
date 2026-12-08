import {defineConfig} from '@playwright/test';
export default defineConfig({
 testDir:'./visual', workers:1,
 use:{baseURL:'http://127.0.0.1:4180',launchOptions:{executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',args:['--no-sandbox']}},
});
