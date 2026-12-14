"""Routes for rsstag"""

from typing import List, Optional, Iterable
import itertools
import inspect
import functools
from werkzeug.routing import Map, Rule


def route(url: str, methods: List[str]):
    """Decorator to register handler routes without editing the static list."""

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            return func(*args, **kwargs)

        routes = getattr(func, "_rsstag_routes", [])
        routes.append({"url": url, "endpoint": func.__name__, "methods": methods})
        setattr(wrapper, "_rsstag_routes", routes)
        return wrapper

    return decorator


def _collect_decorated_routes(handlers: object) -> List[dict]:
    collected_routes: List[dict] = []
    for attr_name in dir(handlers):
        attr = getattr(handlers, attr_name)
        if not inspect.ismethod(attr):
            continue
        routes = getattr(attr, "_rsstag_routes", None)
        if routes:
            collected_routes.extend(routes)
    return collected_routes


class RSSTagRoutes:
    """Routes list and mapping for rsstag"""

    def __init__(self, host: str, handlers: Optional[object] = None) -> None:
        self._host = host
        self._default_routes = [
            {"url": "/", "endpoint": "on_root_get", "methods": ["GET"]},
            {"url": "/login", "endpoint": "on_login_get", "methods": ["GET"]},
            {"url": "/login", "endpoint": "on_login_post", "methods": ["POST"]},
            {"url": "/register", "endpoint": "on_register_get", "methods": ["GET"]},
            {"url": "/register", "endpoint": "on_register_post", "methods": ["POST"]},
            {"url": "/logout", "endpoint": "on_logout_get", "methods": ["GET"]},
            {
                "url": "/login/google/auth",
                "endpoint": "on_login_google_auth_get",
                "methods": ["GET"],
            },
            {
                "url": "/login/x/auth",
                "endpoint": "on_login_x_auth_get",
                "methods": ["GET"],
            },
            {
                "url": "/oauth2callback",
                "endpoint": "on_oauth2callback_get",
                "methods": ["GET"],
            },
            {
                "url": "/x/oauth2callback",
                "endpoint": "on_x_oauth2callback_get",
                "methods": ["GET"],
            },
            {
                "url": "/provider/feeds",
                "endpoint": "on_provider_feeds_get_post",
                "methods": ["GET", "POST"],
            },
            {
                "url": "/data-sources",
                "endpoint": "on_data_sources_get",
                "methods": ["GET"],
            },
            {
                "url": "/provider/<string:provider>",
                "endpoint": "on_provider_detail_get",
                "methods": ["GET"],
            },
            {
                "url": "/provider/<string:provider>",
                "endpoint": "on_provider_detail_post",
                "methods": ["POST"],
            },
            {
                "url": "/provider/<string:provider>/feeds",
                "endpoint": "on_provider_feeds_get_post",
                "methods": ["GET", "POST"],
            },
            {
                "url": "/provider/<string:provider>/prune-data",
                "endpoint": "on_provider_prune_data_post",
                "methods": ["POST"],
            },
            {
                "url": "/group/tag/<int:page_number>",
                "endpoint": "on_group_by_tags_get",
                "methods": ["GET"],
            },
            {"url": "/tags/canvas", "endpoint": "on_tags_canvas_get", "methods": ["GET"]},
            {"url": "/api/tags/canvas", "endpoint": "on_tags_canvas_data_get", "methods": ["GET"]},
            {
                "url": "/api/tags/user-rank",
                "endpoint": "on_tags_user_rank_post",
                "methods": ["POST"],
            },
            {
                "url": "/group/rake-dyn/<int:page_number>",
                "endpoint": "on_group_by_rake_dyn_get",
                "methods": ["GET"],
            },
            {
                "url": "/group/yake-dyn/<int:page_number>",
                "endpoint": "on_group_by_yake_dyn_get",
                "methods": ["GET"],
            },
            {
                "url": "/group/tag/startwith/<string:letter>/<int:page_number>",
                "endpoint": "on_group_by_tags_startwith_get",
                "methods": ["GET"],
            },
            {
                "url": "/group/category",
                "endpoint": "on_group_by_category_get",
                "methods": ["GET"],
            },
            {
                "url": "/group/tags-categories/<int:page_number>",
                "endpoint": "on_group_by_tags_categories_get",
                "methods": ["GET"],
            },
            {
                "url": "/tags/category/<string:quoted_category>/<int:page_number>",
                "endpoint": "on_group_by_tags_by_category_get",
                "methods": ["GET"],
            },
            {
                "url": "/refresh",
                "endpoint": "on_refresh_get_post",
                "methods": ["GET", "POST"],
            },
            {
                "url": "/tag/<string:quoted_tag>",
                "endpoint": "on_tag_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag/<string:quoted_tag>/feeds",
                "endpoint": "on_tag_feeds_get",
                "methods": ["GET"],
            },
            {
                "url": "/entity/<string:quoted_tag>",
                "endpoint": "on_entity_get",
                "methods": ["GET"],
            },
            {
                "url": "/entity-grouped-snippets/<string:quoted_tag>",
                "endpoint": "on_entity_grouped_snippets_get",
                "methods": ["GET"],
            },
            {
                "url": "/category/<string:quoted_category>",
                "endpoint": "on_category_get",
                "methods": ["GET"],
            },
            {
                "url": "/feed/<string:quoted_feed>",
                "endpoint": "on_feed_get",
                "methods": ["GET"],
            },
            {
                "url": "/canvas",
                "endpoint": "on_canvas_get",
                "methods": ["GET"],
            },
            {
                "url": "/hierarchy",
                "endpoint": "on_hierarchy_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-hierarchy",
                "endpoint": "on_tag_hierarchy_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-hierarchy/",
                "endpoint": "on_tag_hierarchy_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-ngram-chart",
                "endpoint": "on_tag_ngram_chart_get",
                "methods": ["GET"],
            },
            {
                "url": "/read/posts",
                "endpoint": "on_read_posts_post",
                "methods": ["POST"],
            },
            {
                "url": "/read/category",
                "endpoint": "on_read_category_post",
                "methods": ["POST"],
            },
            {
                "url": "/read/feed",
                "endpoint": "on_read_feed_post",
                "methods": ["POST"],
            },
            {
                "url": "/posts-content",
                "endpoint": "on_posts_content_post",
                "methods": ["POST"],
            },
            {
                "url": "/post-links/<string:post_id>",
                "endpoint": "on_post_links_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-snippet-tags/<string:post_id>",
                "endpoint": "on_post_snippet_tags_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/topic-tags",
                "endpoint": "on_topic_tags_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/posts-topics",
                "endpoint": "on_posts_topics_post",
                "methods": ["POST"],
            },
            {
                "url": "/post-grouped",
                "endpoint": "on_post_grouped_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-grouped/<string:pids>",
                "endpoint": "on_post_grouped_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-canvas/<string:pid>/topics",
                "endpoint": "on_post_canvas_topics",
                "methods": ["GET", "POST"],
            },
            {
                "url": "/post-canvas/<string:pids>",
                "endpoint": "on_post_canvas_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-canvas",
                "endpoint": "on_post_canvas_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-compare/<string:pids>",
                "endpoint": "on_post_compare_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-graph/<string:pids>",
                "endpoint": "on_post_graph_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-grouped-snippets/<string:pids>",
                "endpoint": "on_post_grouped_snippets_get",
                "methods": ["GET"],
            },
            {
                "url": "/topic-grouped-snippets",
                "endpoint": "on_topic_grouped_snippets_get",
                "methods": ["GET"],
            },
            {
                "url": "/topics-mindmap",
                "endpoint": "on_topics_mindmap_get",
                "methods": ["GET"],
            },
            {
                "url": "/topic-hierarchy",
                "endpoint": "on_topic_hierarchy_get",
                "methods": ["GET"],
            },
            {
                "url": "/topics-list",
                "endpoint": "on_topics_list_get",
                "methods": ["GET"],
            },
            {
                "url": "/topics-list/<int:page_number>",
                "endpoint": "on_topics_list_get",
                "methods": ["GET"],
            },
            {"url": "/status", "endpoint": "on_status_get", "methods": ["GET"]},
            {"url": "/settings", "endpoint": "on_settings_post", "methods": ["POST"]},
            {
                "url": "/posts/with/tags/<string:s_tags>",
                "endpoint": "on_get_posts_with_tags",
                "methods": ["GET"],
            },
            {
                "url": "/sentences/with/tags/<string:s_tags>",
                "endpoint": "on_get_sentences_with_tags",
                "methods": ["GET"],
            },
            {
                "url": "/s-tree/<string:tag>",
                "endpoint": "on_s_tree_get",
                "methods": ["GET"],
            },
            {"url": "/posts-search", "endpoint": "on_posts_search_get", "methods": ["GET"]},
            {
                "url": "/posts-search/canvas",
                "endpoint": "on_posts_search_canvas_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/posts-search/canvas",
                "endpoint": "on_posts_search_canvas_posts_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/posts-search/topics",
                "endpoint": "on_posts_search_topics_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/posts-search/filter",
                "endpoint": "on_posts_search_filter_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/posts-search/rank",
                "endpoint": "on_posts_search_rank_post",
                "methods": ["POST"],
            },
            {
                "url": "/posts/<string:pids>",
                "endpoint": "on_posts_get",
                "methods": ["GET"],
            },
            {
                "url": "/posts/cluster/<int:cluster>",
                "endpoint": "on_cluster_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-siblings/<string:tag>",
                "endpoint": "on_get_tag_siblings",
                "methods": ["GET"],
            },
            {
                "url": "/tag-similar/<string:model>/<string:tag>",
                "endpoint": "on_get_tag_similar",
                "methods": ["GET"],
            },
            {
                "url": "/tag-pmi/<string:tag>",
                "endpoint": "on_get_tag_pmi",
                "methods": ["GET"],
            },
            {
                "url": "/tag-similar-tags/<string:tags>",
                "endpoint": "on_get_tag_similar_tags",
                "methods": ["GET"],
            },
            {
                "url": "/tags-search",
                "endpoint": "on_post_tags_search",
                "methods": ["POST"],
            },
            {
                "url": "/topics-search",
                "endpoint": "on_topics_search",
                "methods": ["POST"],
            },
            {"url": "/speech", "endpoint": "on_post_speech", "methods": ["POST"]},
            {
                "url": "/tag-info/<string:tag>",
                "endpoint": "on_get_tag_page",
                "methods": ["GET"],
            },
            {
                "url": "/context-tags/<string:tags>",
                "endpoint": "on_get_context_tags",
                "methods": ["GET"],
            },
            {
                "url": "/api/tag-net/<string:tag>",
                "endpoint": "on_get_tag_net",
                "methods": ["GET"],
            },
            {"url": "/tag-net", "endpoint": "on_get_tag_net_page", "methods": ["GET"]},
            {
                "url": "/api/context-filter",
                "endpoint": "on_context_filter_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/context-filter/tag",
                "endpoint": "on_context_filter_add_tag",
                "methods": ["POST"],
            },
            {
                "url": "/api/context-filter/tag",
                "endpoint": "on_context_filter_remove_tag",
                "methods": ["DELETE"],
            },
            {
                "url": "/api/context-filter/item",
                "endpoint": "on_context_filter_add_item",
                "methods": ["POST"],
            },
            {
                "url": "/api/context-filter/item",
                "endpoint": "on_context_filter_remove_item",
                "methods": ["DELETE"],
            },
            {
                "url": "/api/context-filter/clear",
                "endpoint": "on_context_filter_clear",
                "methods": ["POST"],
            },
            {
                "url": "/api/context-filter/suggestions",
                "endpoint": "on_context_filter_suggestions",
                "methods": ["POST"],
            },
            {
                "url": "/tags/sentiment/<string:sentiment>/<int:page_number>",
                "endpoint": "on_group_by_tags_sentiment",
                "methods": ["GET"],
            },
            {
                "url": "/groups/<int:page_number>",
                "endpoint": "on_get_groups",
                "methods": ["GET"],
            },
            {
                "url": "/tags/group/<string:group>/<int:page_number>",
                "endpoint": "on_group_by_tags_group",
                "methods": ["GET"],
            },
            {
                "url": "/tag-dates/<string:tag>",
                "endpoint": "on_tag_dates_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-specific/<string:tag>",
                "endpoint": "on_tag_specific_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-specific1/<string:tag>",
                "endpoint": "on_tag_specific1_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-topics/<string:tag>",
                "endpoint": "on_tag_topics_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-clusters/<string:tag>",
                "endpoint": "on_tag_clusters_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-tfidf/<string:tag>",
                "endpoint": "on_tag_tfidf_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-ba-surprise/<string:tag>",
                "endpoint": "on_tag_ba_surprise_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-rake-dyn/<string:tag>",
                "endpoint": "on_tag_rake_dyn_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-yake-dyn/<string:tag>",
                "endpoint": "on_tag_yake_dyn_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-entities/<string:tag>",
                "endpoint": "on_tag_entities_get",
                "methods": ["GET"],
            },
            {
                "url": "/topics-texts/<string:tag>",
                "endpoint": "on_topics_texts_get",
                "methods": ["GET"],
            },
            {
                "url": "/wordtree-texts/<string:tag>",
                "endpoint": "on_wordtree_texts_get",
                "methods": ["GET"],
            },
            {
                "url": "/topics/<int:page_number>",
                "endpoint": "on_topics_get",
                "methods": ["GET"],
            },
            {"url": "/clusters", "endpoint": "on_clusters_get", "methods": ["GET"]},
            {
                "url": "/clusters-dyn",
                "endpoint": "on_clusters_dyn_get",
                "methods": ["GET"],
            },
            {
                "url": "/clusters-topics-dyn",
                "endpoint": "on_clusters_topics_dyn_get",
                "methods": ["GET"],
            },
            {
                "url": "/clusters-topics-dyn-sentences",
                "endpoint": "on_clusters_topics_dyn_sentences_post",
                "methods": ["POST"],
            },
            {
                "url": "/sentence-clusters",
                "endpoint": "on_sentence_clusters_get",
                "methods": ["GET"],
            },
            {
                "url": "/sentence-clusters/<int:cluster_id>",
                "endpoint": "on_sentence_cluster_get",
                "methods": ["GET"],
            },
            {
                "url": "/telegram-auth",
                "endpoint": "on_telegram_auth_post",
                "methods": ["POST"],
            },
            {
                "url": "/telegram-mark",
                "endpoint": "on_mark_telegram_posts_post",
                "methods": ["POST"],
            },
            {
                "url": "/gmail-sort",
                "endpoint": "on_gmail_sort_post",
                "methods": ["POST"],
            },
            {
                "url": "/tfidf-tags",
                "endpoint": "on_tfidf_tags_get",
                "methods": ["GET"],
            },
            {
                "url": "/ba-surprise",
                "endpoint": "on_ba_surprise_get",
                "methods": ["GET"],
            },
            {
                "url": "/openai",
                "endpoint": "on_openai_post",
                "methods": ["POST"],
            },
            {
                "url": "/openai/summary",
                "endpoint": "on_openai_summary_post",
                "methods": ["POST"],
            },
            {
                "url": "/sunburst/<string:tags>",
                "endpoint": "on_sunburst_get",
                "methods": ["GET"],
            },
            {
                "url": "/tree/<string:tags>",
                "endpoint": "on_sunburst_get",
                "methods": ["GET"],
            },
            {
                "url": "/chain/<string:tags>",
                "endpoint": "on_chain_get",
                "methods": ["GET"],
            },
            {
                "url": "/prefixes/all/<int:prefix_len>",
                "endpoint": "on_prefixes_all_get",
                "methods": ["GET"],
            },
            {
                "url": "/prefixes/words/<string:prefix>",
                "endpoint": "on_prefixes_words_get",
                "methods": ["GET"],
            },
            {
                "url": "/prefixes/prefix/<string:prefix>",
                "endpoint": "on_prefixes_prefix_get",
                "methods": ["GET"],
            },
            {
                "url": "/chat",
                "endpoint": "on_chat_post",
                "methods": ["POST"],
            },
            {
                "url": "/tag-contexts-classification/<string:tag>",
                "endpoint": "on_tag_contexts_classification_get",
                "methods": ["GET"],
            },
            {
                "url": "/tasks",
                "endpoint": "on_tasks_get",
                "methods": ["GET"],
            },
            {
                "url": "/tasks/current",
                "endpoint": "on_tasks_current_get",
                "methods": ["GET"],
            },
            {
                "url": "/tasks",
                "endpoint": "on_tasks_post",
                "methods": ["POST"],
            },
            {
                "url": "/tasks/remove/<string:task_id>",
                "endpoint": "on_tasks_remove_post",
                "methods": ["POST"],
            },
            {
                "url": "/tasks/retry/<string:task_id>",
                "endpoint": "on_tasks_retry_post",
                "methods": ["POST"],
            },
            {
                "url": "/metadata",
                "endpoint": "on_metadata_get",
                "methods": ["GET"],
            },
            {
                "url": "/metadata",
                "endpoint": "on_metadata_post",
                "methods": ["POST"],
            },
            {
                "url": "/processing",
                "endpoint": "on_processing_get",
                "methods": ["GET"],
            },
            {
                "url": "/processing/reset",
                "endpoint": "on_processing_reset_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/topic-snippets/<string:pids>",
                "endpoint": "on_topic_snippets_api_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/mindmap-node-data",
                "endpoint": "on_mindmap_node_data_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/sentence-clusters/<int:cluster_id>/topic-snippets",
                "endpoint": "on_sentence_cluster_topic_snippets_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-snippet-context/<string:post_id>",
                "endpoint": "on_post_snippet_context_post",
                "methods": ["POST"],
            },
            {
                "url": "/read/snippets",
                "endpoint": "on_read_snippets_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/quality/scan",
                "endpoint": "on_quality_scan_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/provider/feed/download",
                "endpoint": "on_provider_feed_download_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/provider/feeds/refresh",
                "endpoint": "on_provider_feeds_refresh_post",
                "methods": ["POST"],
            },
            {
                "url": "/delete-feeds-categories",
                "endpoint": "on_delete_feeds_categories_post",
                "methods": ["POST"],
            },
            {
                "url": "/tag-grouped-topics/<string:tag>",
                "endpoint": "on_tag_grouped_topics_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-llm-topics/<string:tag>",
                "endpoint": "on_tag_llm_topics_get",
                "methods": ["GET"],
            },
            {
                "url": "/workers",
                "endpoint": "on_workers_get",
                "methods": ["GET"],
            },
            {
                "url": "/workers/spawn",
                "endpoint": "on_workers_spawn_post",
                "methods": ["POST"],
            },
            {
                "url": "/workers/kill/<int:worker_id>",
                "endpoint": "on_workers_kill_post",
                "methods": ["POST"],
            },
            {
                "url": "/workers/delete/<int:worker_id>",
                "endpoint": "on_workers_delete_post",
                "methods": ["POST"],
            },
            {
                "url": "/post-grouping-cache",
                "endpoint": "on_post_grouping_cache_get",
                "methods": ["GET"],
            },
            {
                "url": "/post-grouping-cache/delete",
                "endpoint": "on_post_grouping_cache_delete_post",
                "methods": ["POST"],
            },
            {
                "url": "/post-grouping-cache/purge",
                "endpoint": "on_post_grouping_cache_purge_post",
                "methods": ["POST"],
            },
            {
                "url": "/statistics",
                "endpoint": "on_statistics_get",
                "methods": ["GET"],
            },
            {
                "url": "/tokens",
                "endpoint": "on_tokens_get",
                "methods": ["GET"],
            },
            {
                "url": "/tokens/create",
                "endpoint": "on_tokens_create_post",
                "methods": ["POST"],
            },
            {
                "url": "/tokens/delete/<string:token>",
                "endpoint": "on_tokens_delete_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/external-workers/claim",
                "endpoint": "on_external_workers_claim_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/external-workers/submit",
                "endpoint": "on_external_workers_submit_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/mindmap-tag-search",
                "endpoint": "on_mindmap_tag_search_get",
                "methods": ["GET"],
            },
            {
                "url": "/download/posts",
                "endpoint": "on_download_posts_get",
                "methods": ["GET"],
            },
            {
                "url": "/prune-data",
                "endpoint": "on_prune_data_post",
                "methods": ["POST"],
            },
            {
                "url": "/download/posts/<string:post_id>",
                "endpoint": "on_download_post_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-context-tree/<string:tag>",
                "endpoint": "on_tag_context_tree_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-concordance/<string:tag>",
                "endpoint": "on_tag_concordance_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-context-wall/<string:tag>",
                "endpoint": "on_tag_context_wall_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-explorer/<string:tag>",
                "endpoint": "on_tag_explorer_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/chats",
                "endpoint": "on_chats_list_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/chats",
                "endpoint": "on_chats_create_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/chats/<string:chat_id>",
                "endpoint": "on_chats_detail_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/chats/<string:chat_id>/messages",
                "endpoint": "on_chats_message_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/chats/<string:chat_id>/rename",
                "endpoint": "on_chats_rename_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/chats/<string:chat_id>/delete",
                "endpoint": "on_chats_delete_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/chats/<string:chat_id>/fork",
                "endpoint": "on_chats_fork_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/chats/<string:chat_id>/context",
                "endpoint": "on_chats_context_post",
                "methods": ["POST"],
            },
            {"url": "/anthologies", "endpoint": "on_anthologies_get", "methods": ["GET"]},
            {
                "url": "/anthologies/<string:anthology_id>",
                "endpoint": "on_anthologies_detail_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/anthologies",
                "endpoint": "on_anthologies_api_list_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/anthologies",
                "endpoint": "on_anthologies_api_create_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/anthologies/<string:anthology_id>",
                "endpoint": "on_anthologies_api_detail_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/anthologies/<string:anthology_id>",
                "endpoint": "on_anthologies_api_delete",
                "methods": ["DELETE"],
            },
            {
                "url": "/api/anthologies/<string:anthology_id>/clusters/<string:cluster_id>",
                "endpoint": "on_anthologies_api_cluster_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/anthologies/<string:anthology_id>/retry",
                "endpoint": "on_anthologies_api_retry_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/anthologies/<string:anthology_id>/read",
                "endpoint": "on_anthologies_api_read_post",
                "methods": ["POST"],
            },
            {"url": "/summary-tree/", "endpoint": "on_summary_tree_get", "methods": ["GET"]},
            {
                "url": "/summary-tree/<string:tree_id>",
                "endpoint": "on_summary_tree_detail_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/summary-trees",
                "endpoint": "on_summary_trees_api_list_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/summary-trees",
                "endpoint": "on_summary_trees_api_create_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/summary-trees/<string:tree_id>",
                "endpoint": "on_summary_trees_api_detail_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/summary-trees/<string:tree_id>",
                "endpoint": "on_summary_trees_api_delete",
                "methods": ["DELETE"],
            },
            {
                "url": "/api/summary-trees/<string:tree_id>/retry",
                "endpoint": "on_summary_trees_api_retry_post",
                "methods": ["POST"],
            },
            {
                "url": "/compare-feeds/",
                "endpoint": "on_feed_review_get",
                "methods": ["GET"],
            },
            {
                "url": "/compare-feeds/<string:review_id>",
                "endpoint": "on_feed_review_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/feed-reviews",
                "endpoint": "on_feed_reviews_api_create_post",
                "methods": ["POST"],
            },
            {
                "url": "/api/feed-reviews/<string:review_id>",
                "endpoint": "on_feed_reviews_api_detail_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/feed-reviews/<string:review_id>",
                "endpoint": "on_feed_reviews_api_delete",
                "methods": ["DELETE"],
            },
            {
                "url": "/api/feed-reviews/<string:review_id>/retry",
                "endpoint": "on_feed_reviews_api_retry_post",
                "methods": ["POST"],
            },
            {"url": "/paths", "endpoint": "on_paths_page_get", "methods": ["GET"]},
            {"url": "/api/paths", "endpoint": "on_paths_list_get", "methods": ["GET"]},
            {"url": "/api/paths", "endpoint": "on_paths_create_post", "methods": ["POST"]},
            {
                "url": "/api/paths/<string:path_id>",
                "endpoint": "on_paths_detail_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/paths/<string:path_id>/recommendations",
                "endpoint": "on_path_recommendations_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/paths/<string:path_id>/cluster-recommendations",
                "endpoint": "on_path_cluster_recommendations_get",
                "methods": ["GET"],
            },
            {
                "url": "/api/paths/<string:path_id>",
                "endpoint": "on_paths_delete",
                "methods": ["DELETE"],
            },
            {
                "url": "/paths/posts/<string:path_id>",
                "endpoint": "on_path_posts_get",
                "methods": ["GET"],
            },
            {
                "url": "/paths/sentences/<string:path_id>",
                "endpoint": "on_path_sentences_get",
                "methods": ["GET"],
            },
            {
                "url": "/tag-grouped-snippets/<string:tag>",
                "endpoint": "on_tag_grouped_snippets_get",
                "methods": ["GET"],
            },
        ]

        decorated_routes = (
            _collect_decorated_routes(handlers) if handlers is not None else []
        )
        self._routes = self._merge_routes(decorated_routes, self._default_routes)

        self._rules = []
        for route in self._routes:
            self._rules.append(
                Rule(route["url"], endpoint=route["endpoint"], methods=route["methods"])
            )
        self._werkzeug_routes = Map(self._rules)

    @staticmethod
    def _merge_routes(
        routes: Iterable[dict], fallback_routes: Iterable[dict]
    ) -> List[dict]:
        seen = set()
        merged_routes = []
        for route in itertools.chain(routes, fallback_routes):
            key = (route["url"], route["endpoint"], tuple(route["methods"]))
            if key in seen:
                continue
            seen.add(key)
            merged_routes.append(route)
        return merged_routes

    def get_routes(self) -> List[dict]:
        """Get routes list"""
        return self._routes

    def get_werkzeug_routes(self) -> object:
        """Get werkzeug generated routes"""
        return self._werkzeug_routes

    """def get_url_by_endpoint(self, endpoint=None, params=None, full_url=False):
        url = None
        if endpoint:
            if not params:
                params = {}
            if full_url or params:
                all_urls = self.routes.bind(self.request.environ['HTTP_HOST'], '/')
                url = all_urls.build(endpoint, params, force_external=full_url)
            else:
                url = next(self.routes.iter_rules(endpoint=endpoint))
        return url"""

    def get_url_by_endpoint(
        self, endpoint: str, params: dict = None, full_url: bool = False
    ) -> Optional[str]:
        """Return url by endpoint"""
        if not endpoint:
            return None

        rule = next(self._werkzeug_routes.iter_rules(endpoint=endpoint))
        if not rule:
            return None

        all_urls = self._werkzeug_routes.bind(self._host, "/")
        url = all_urls.build(endpoint, params, force_external=full_url)

        return url

    def bind_to_environ(self, environ: dict):
        return self._werkzeug_routes.bind_to_environ(environ)
