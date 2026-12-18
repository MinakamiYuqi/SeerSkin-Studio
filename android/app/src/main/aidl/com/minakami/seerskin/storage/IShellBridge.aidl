package com.minakami.seerskin.storage;

interface IShellBridge {
    String exec(String command) = 1;
    void destroy() = 16777114;
}
