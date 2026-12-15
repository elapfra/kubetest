"""Utility functions for kubetest."""

import logging
import time
import uuid
from typing import Any, Dict, Mapping, Union

import urllib3
from kubernetes import client
from kubernetes.client.rest import ApiException

from kubetest.condition import Condition

log = logging.getLogger("kubetest")


def raw_request(
    api_client: client.ApiClient,
    method: str,
    resource_path: str,
    path_params: Dict[str, str] = None,
    query_params: Dict[str, str] = None,
    header_params: Dict[str, str] = None,
    body: Any = None,
    _request_timeout=None,
) -> urllib3.HTTPResponse:
    """Issue an authenticated request to an arbitrary Kubernetes API path.

    Args:
        api_client: The API client to issue the request with.
        method: The HTTP request method, e.g. 'GET'.
        resource_path: The API path, with ``{placeholders}`` for the path params.
        path_params: Values for the placeholders in the resource path.
        query_params: Any query parameters for the request.
        header_params: Any headers for the request.
        body: The request body.
        _request_timeout: The request timeout, or a (connect, read) tuple.

    Returns:
        The unread HTTP response.

    Raises:
        ApiException: The response status is not 2xx.
    """
    request = api_client.param_serialize(
        method=method,
        resource_path=resource_path,
        path_params=path_params,
        query_params=query_params,
        header_params=header_params,
        body=body,
        auth_settings=["BearerToken"],
    )
    resp = api_client.call_api(*request, _request_timeout=_request_timeout)
    if not 200 <= resp.status <= 299:
        resp.read()
        raise ApiException.from_response(http_resp=resp, body=None, data=None)
    return resp.response


def read_pod_log(
    api_client: client.ApiClient, name: str, namespace: str, **kwargs
) -> str:
    """Read the logs of a Pod's container as text.

    ``read_namespaced_pod_log`` returns the repr of the raw bytes with
    kubernetes>=36, so the unread response is fetched and decoded here.

    Args:
        api_client: The API client to issue the request with.
        name: The name of the Pod.
        namespace: The namespace of the Pod.
        kwargs: Additional arguments for ``read_namespaced_pod_log``.

    Returns:
        The logs.
    """
    http_response = client.CoreV1Api(api_client=api_client).read_namespaced_pod_log(
        name=name, namespace=namespace, _preload_content=False, **kwargs
    )
    return http_response.data.decode("utf-8", errors="replace")


def new_namespace(test_name: str) -> str:
    """Create a new namespace for the given test name.

    Kubernetes namespace names follow a DNS-1123 label that consists of lower case
    alphanumeric characters or '-' and must start with an alphanumeric.

    The test name and current timestamp are formatted to comply to this spec and
    appended to the 'kubetest' prefix.

    Args:
        test_name: The name of the test case for the namespace.

    Returns:
        The namespace name.
    """
    prefix = "kubetest"
    timestamp = str(int(time.time()))
    test_uuid = str(uuid.uuid4())[:8]
    test_name = test_name.replace("_", "-").lower()
    test_name = test_name.replace("[", "-")
    test_name = test_name.replace("]", "-")

    # The length of a resource name in Kubernetes may not exceed 63
    # characters. Check the length of all components (+3 for the dashes
    # joining the components). If the total length exceeds 63, truncate
    # the test name.
    name_len = len(prefix) + len(test_uuid) + len(timestamp) + len(test_name) + 3

    if name_len > 63:
        test_name = test_name[: -(name_len - 63)]

    composed_name = "-".join((prefix, test_uuid, timestamp, test_name))
    # Make sure truncated name does not end with "-"
    while composed_name.endswith("-"):
        composed_name = composed_name[:-1]

    return composed_name


def selector_string(selectors: Mapping[str, str]) -> str:
    """Create a selector string from the given dictionary of selectors.

    Args:
        selectors: The selectors to stringify.

    Returns:
        The selector string for the given dictionary.
    """
    return ",".join(
        [f"{k}={v}" if v is not None else f"{k}" for k, v in selectors.items()]
    )


def selector_kwargs(
    fields: Mapping[str, str] = None,
    labels: Mapping[str, str] = None,
) -> Dict[str, str]:
    """Create a dictionary of kwargs for Kubernetes object selectors.

    Args:
        fields: A mapping of fields used to restrict the returned collection of
            Objects to only those which match these field selectors. By default,
            no restricting is done.
        labels: A mapping of labels used to restrict the returned collection of
            Objects to only those which match these label selectors. By default,
            no restricting is done.

    Returns:
        A dictionary that can be used as kwargs for many Kubernetes API calls for
        label and field selectors.
    """
    kwargs = {}
    if fields is not None:
        kwargs["field_selector"] = selector_string(fields)
    if labels is not None:
        kwargs["label_selector"] = selector_string(labels)

    return kwargs


def wait_for_condition(
    condition: Condition,
    timeout: int = None,
    interval: Union[int, float] = 1,
    fail_on_api_error: bool = True,
) -> None:
    """Wait for a condition to be met.

    Args:
        condition: The Condition to wait for.
        timeout: The maximum time to wait, in seconds, for the condition to be met.
            If unspecified, this function will wait indefinitely. If specified and
            the timeout is met or exceeded, a TimeoutError will be raised.
        interval: The time, in seconds, to wait before re-checking the condition.
        fail_on_api_error: Fail the condition checks if a Kubernetes API error is
            incurred. An API error can be raised for a number of reasons, including
            a Pod being restarted and temporarily unavailable. Disabling this will
            cause those errors to be ignored, allowing the check to continue until
            timeout or resolution. (default: True).

    Raises:
        TimeoutError: The specified timeout was exceeded.
    """
    log.info(f"waiting for condition: {condition}")

    # define the maximum time to wait. once this is met, we should
    # stop waiting.
    max_time = None
    if timeout is not None:
        max_time = time.time() + timeout

    # start the wait block
    start = time.time()
    while True:
        if max_time and time.time() >= max_time:
            raise TimeoutError(
                f"timed out ({timeout}s) while waiting for condition {condition}"
            )

        # check if the condition is met and break out if it is
        try:
            if condition.check():
                break
        except ApiException as e:
            log.warning(f"got api exception while waiting: {e}")
            if fail_on_api_error:
                raise

        # if the condition is not met, sleep for the interval
        # to re-check later
        time.sleep(interval)

    end = time.time()
    log.info(f"wait completed (total={end - start}s) {condition}")
