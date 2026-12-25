import "antd/dist/reset.css";
import { App as AntApp, ConfigProvider, theme } from "antd";
import React from "react";
import ReactDOM from "react-dom/client";
import App from "./App";
import "./styles.css";

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider
      theme={{
        algorithm: theme.darkAlgorithm,
        token: {
          colorPrimary: "#3b82f6",
          colorSuccess: "#34d399",
          colorWarning: "#fbbf24",
          colorError: "#f87171",
          colorInfo: "#3b82f6",
          colorLink: "#3b82f6",
          colorBgBase: "#212121",
          colorBgContainer: "#2f2f2f",
          colorBgElevated: "#2f2f2f",
          colorBgLayout: "#212121",
          colorBorder: "#3a3a3a",
          colorBorderSecondary: "#2a2a2a",
          colorText: "#ececec",
          colorTextSecondary: "#b4b4b4",
          colorTextTertiary: "#8e8e8e",
          borderRadius: 8,
          fontFamily:
            "'Inter', 'PingFang SC', 'Microsoft YaHei', system-ui, -apple-system, sans-serif",
          fontFamilyCode:
            "'JetBrains Mono', 'SFMono-Regular', Consolas, 'Liberation Mono', monospace",
        },
        components: {
          Button: {
            controlHeightLG: 44,
            borderRadius: 8,
            primaryShadow: "0 1px 3px rgba(59, 130, 246, 0.25)",
          },
          Input: {
            activeBorderColor: "#3b82f6",
            hoverBorderColor: "#60a5fa",
            borderRadius: 8,
          },
        },
      }}
    >
      <AntApp>
        <App />
      </AntApp>
    </ConfigProvider>
  </React.StrictMode>
);
