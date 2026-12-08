/*!
 * 串站夹具：文件名与 Alpha 期望的业务组件相同，
 * 但内容标识被故意写成 beta（模拟发布构建串站）。
 * @site: beta
 * @component: feedback-widget
 * 合成边界样例，仅用于本地预检。
 */
window.FeedbackWidget = { site: 'beta', component: 'feedback-widget', version: '1.4.0-wrong' };
